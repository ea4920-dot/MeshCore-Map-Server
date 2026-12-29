import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import transform

import app as server
from location_lab import _open_dem, _sample_elevation


class TerrainUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='meshcore-dem-upload-')
        self.old_data = server.DATA
        self.old_db = server.DB
        self.old_token = server.TOKEN
        self.old_dem_env = os.environ.get('DEM_DATA_DIR')
        self.old_max_content_length = server.app.config.get('MAX_CONTENT_LENGTH')
        server.DATA = Path(self.temp.name) / 'data'
        server.DATA.mkdir()
        server.DB = server.DATA / 'wardriver.sqlite'
        server.TOKEN = 'test-upload-token'
        os.environ.pop('DEM_DATA_DIR', None)
        server.app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024
        self.client = server.app.test_client()

    def tearDown(self):
        server.DATA = self.old_data
        server.DB = self.old_db
        server.TOKEN = self.old_token
        server.app.config['MAX_CONTENT_LENGTH'] = self.old_max_content_length
        if self.old_dem_env is None:
            os.environ.pop('DEM_DATA_DIR', None)
        else:
            os.environ['DEM_DATA_DIR'] = self.old_dem_env
        self.temp.cleanup()

    def make_geotiff(self, path, *, crs='EPSG:27700', count=1, nodata=-9999, values=None):
        width = height = 16
        if values is None:
            values = np.arange(width * height, dtype=np.int16).reshape(height, width) + 100
        with rasterio.open(
            path,
            'w',
            driver='GTiff',
            width=width,
            height=height,
            count=count,
            dtype='int16',
            crs=crs,
            transform=from_origin(400_000, 220_000, 50, 50),
            nodata=nodata,
        ) as dataset:
            if count == 1:
                dataset.write(values.astype('int16'), 1)
            else:
                for band in range(1, count + 1):
                    dataset.write(values.astype('int16'), band)
        return Path(path).read_bytes()

    def upload(self, payload, headers=None):
        return self.client.post(
            '/api/terrain/upload',
            data=payload,
            content_type='application/octet-stream',
            headers=headers or {'Authorization': f'Bearer {server.TOKEN}'},
        )

    def test_authentication_and_content_type(self):
        with mock.patch.object(server, 'TOKEN', ''):
            self.assertEqual(self.upload(b'ignored').status_code, 503)
        self.assertEqual(self.upload(b'ignored', headers={'X-Test': 'missing-token'}).status_code, 401)
        self.assertEqual(
            self.upload(b'ignored', headers={'Authorization': 'Bearer wrong'}).status_code,
            401,
        )
        response = self.client.post(
            '/api/terrain/upload',
            data=b'ignored',
            content_type='application/json',
            headers={'Authorization': f'Bearer {server.TOKEN}'},
        )
        self.assertEqual(response.status_code, 415)

    def test_valid_upload_is_atomic_and_returns_metadata(self):
        source = Path(self.temp.name) / 'source.tif'
        payload = self.make_geotiff(source)
        database_sentinel = b'existing SQLite database contents'
        server.DB.write_bytes(database_sentinel)
        response = self.upload(
            payload,
            headers={
                'Authorization': f'Bearer {server.TOKEN}',
                'Content-Disposition': 'attachment; filename="../../wardriver.sqlite"',
            },
        )
        self.assertEqual(response.status_code, 201, response.get_json())
        result = response.get_json()
        self.assertEqual(result['filename'], 'uploaded-terrain.tif')
        self.assertEqual(result['size_bytes'], len(payload))
        self.assertEqual(result['crs'], 'EPSG:27700')
        self.assertEqual(result['resolution'], [50.0, 50.0])
        self.assertLess(result['bounds']['west'], result['bounds']['east'])
        destination = server.DATA / 'dem' / 'uploaded-terrain.tif'
        self.assertEqual(destination.read_bytes(), payload)
        self.assertEqual(server.DB.read_bytes(), database_sentinel)

        with mock.patch.object(server, 'MAX_DEM_UPLOAD_BYTES', len(payload)):
            oversized = self.upload(payload + b'x')
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(destination.read_bytes(), payload)

        invalid = self.upload(b'not a raster')
        self.assertEqual(invalid.status_code, 400)
        self.assertEqual(destination.read_bytes(), payload)
        self.assertEqual(
            list(destination.parent.glob('.terrain-upload-*')),
            [],
        )
        replacement = self.make_geotiff(
            Path(self.temp.name) / 'replacement.tif',
            values=np.full((16, 16), 321, dtype=np.int16),
        )
        replaced = self.upload(replacement)
        self.assertEqual(replaced.status_code, 201, replaced.get_json())
        self.assertEqual(destination.read_bytes(), replacement)
        self.assertEqual(server.DB.read_bytes(), database_sentinel)

    def test_upload_limit_is_independent_of_json_upload_limit(self):
        source = Path(self.temp.name) / 'source.tif'
        payload = self.make_geotiff(source)
        server.app.config['MAX_CONTENT_LENGTH'] = 64
        with mock.patch.object(server, 'MAX_DEM_UPLOAD_BYTES', len(payload) + 1):
            response = self.upload(payload)
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertEqual(server.app.config['MAX_CONTENT_LENGTH'], 64)

    def test_upload_enforces_configured_dem_size_limit(self):
        source = Path(self.temp.name) / 'source.tif'
        payload = self.make_geotiff(source)
        with mock.patch.object(server, 'MAX_DEM_UPLOAD_BYTES', len(payload) - 1):
            response = self.upload(payload)
        self.assertEqual(response.status_code, 413)
        self.assertFalse((server.DATA / 'dem' / 'uploaded-terrain.tif').exists())
        self.assertEqual(list((server.DATA / 'dem').glob('.terrain-upload-*')), [])

    def test_rejects_rasters_without_crs_single_elevation_band_or_data(self):
        cases = (
            ('missing-crs.tif', {'crs': None}, 'coordinate reference'),
            ('multiband.tif', {'count': 2}, 'exactly one elevation band'),
            (
                'nodata-only.tif',
                {'values': np.full((16, 16), -9999, dtype=np.int16)},
                'no readable',
            ),
        )
        for filename, options, expected in cases:
            with self.subTest(filename=filename):
                source = Path(self.temp.name) / filename
                response = self.upload(self.make_geotiff(source, **options))
                self.assertEqual(response.status_code, 400)
                self.assertIn(expected, response.get_json()['detail'])
                self.assertFalse((server.DATA / 'dem' / 'uploaded-terrain.tif').exists())

    def test_custom_dem_directory_and_status_do_not_expose_server_paths(self):
        custom_dir = Path(self.temp.name) / 'custom-dem'
        os.environ['DEM_DATA_DIR'] = str(custom_dir)
        source = Path(self.temp.name) / 'source.tif'
        payload = self.make_geotiff(source)
        response = self.upload(payload)
        self.assertEqual(response.status_code, 201, response.get_json())
        self.assertTrue((custom_dir / 'uploaded-terrain.tif').is_file())
        status = self.client.get('/api/terrain/status')
        self.assertEqual(status.status_code, 200)
        self.assertTrue(status.get_json()['available'])
        self.assertNotIn(str(custom_dir), status.get_data(as_text=True))
        self.assertNotIn(server.TOKEN, status.get_data(as_text=True))

    def test_installed_upload_is_immediately_usable_by_terrain_reader(self):
        source = Path(self.temp.name) / 'source.tif'
        payload = self.make_geotiff(source)
        response = self.upload(payload)
        self.assertEqual(response.status_code, 201, response.get_json())
        datasets, _, _ = _open_dem(str(server.DATA / 'dem'))
        try:
            self.assertEqual(len(datasets), 1)
            longitude, latitude = transform('EPSG:27700', 'EPSG:4326', [400_400], [219_600])
            elevation = _sample_elevation(datasets, latitude[0], longitude[0])
            self.assertIsNotNone(elevation)
        finally:
            for dataset in datasets:
                dataset.close()
        self.assertTrue(self.client.get('/api/terrain/status').get_json()['available'])

    def test_status_area_covers_every_terrain_file(self):
        import rasterio
        from rasterio.transform import from_bounds
        folder = server.DATA / 'dem'
        folder.mkdir(parents=True, exist_ok=True)
        for name, west in (('a.tif', -3), ('b.tif', -1)):
            with rasterio.open(folder / name, 'w', driver='GTiff', width=4, height=4, count=1, dtype='float32',
                               crs='EPSG:4326', transform=from_bounds(west, 51, west + 2, 52, 4, 4)) as out:
                out.write(np.ones((1, 4, 4), 'float32'))
        status = self.client.get('/api/terrain/status').get_json()
        self.assertAlmostEqual(status['bounds']['east'], -1)
        for side, value in (('west', -3), ('south', 51), ('east', 1), ('north', 52)):
            self.assertAlmostEqual(status['area'][side], value)

    def test_status_reports_no_dem_without_revealing_configuration(self):
        response = self.client.get('/api/terrain/status')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {'available': False, 'filename': None})


if __name__ == '__main__':
    unittest.main()
