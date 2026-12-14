(function () {
  const form = document.getElementById('managedTerrainUpload');
  const message = document.getElementById('managedTerrainMessage');
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

  function describe(status) {
    const engine = status.rf_engine || {};
    if (status.state === 'active' && engine.native_crc_covlib) return 'Terrain active. Native CRC-Covlib P.1812 engine ready.';
    if (status.state === 'active') return 'Terrain active (RF engine: ' + (engine.crc_engine || 'unknown') + ').';
    if (status.terrain_error) return 'Terrain preparation failed: ' + status.terrain_error;
    return 'Awaiting terrain. RF assessment is disabled until a DEM is uploaded.';
  }

  async function activationStatus() {
    const response = await fetch('/api/terrain/activation', {cache: 'no-store'});
    if (!response.ok) throw new Error('HTTP ' + response.status);
    return response.json();
  }

  // The server stops briefly while it prepares the uploaded terrain, so
  // connection failures here are expected until it comes back.
  async function followActivation(previousUpdate) {
    const deadline = Date.now() + 30 * 60 * 1000;
    while (Date.now() < deadline) {
      await sleep(4000);
      let status;
      try { status = await activationStatus(); }
      catch (error) { message.textContent = 'Preparing terrain; the server is restarting its workers...'; continue; }
      if (status.pending || !status.updated_at || status.updated_at === previousUpdate) {
        message.textContent = 'Preparing terrain...';
        continue;
      }
      message.textContent = status.upload_error ? 'Terrain upload rejected: ' + status.upload_error + ' ' + describe(status) : describe(status);
      return;
    }
    message.textContent = 'Terrain preparation is taking longer than expected; check the container logs.';
  }

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    const file = form.querySelector('input[type=file]').files[0];
    const token = form.querySelector('input[type=password]');
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      let previousUpdate = null;
      try { previousUpdate = (await activationStatus()).updated_at || null; } catch (error) { /* status unavailable; follow any update */ }
      const response = await fetch('/api/terrain/upload', {method: 'POST', headers: {'Content-Type': 'application/octet-stream', Authorization: 'Bearer ' + token.value}, body: file});
      const result = await response.json();
      if (!response.ok) { message.textContent = result.detail ? result.error + ': ' + result.detail : (result.error || 'Upload failed'); return; }
      if (result.automatic_activation) {
        message.textContent = 'Upload staged. Preparing terrain; this page will update when it is active.';
        await followActivation(previousUpdate);
      } else {
        message.textContent = 'Terrain uploaded.';
      }
    } catch (error) { message.textContent = 'Upload failed: ' + error.message; }
    finally { token.value = ''; button.disabled = false; }
  });

  activationStatus().then(status => { if (status.managed) message.textContent = describe(status); }).catch(() => {});
})();
