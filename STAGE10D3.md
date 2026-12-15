# Optional ITU digital maps

Default: leave RF_CRC_ITU_MAP_DIR unset. No download or map loading is attempted. The native MeshCore P.1812 adapter explicitly sets DN=40 and N0=320; this patch does not change those values or enable automatic refractivity.

For operators who have obtained the maps under applicable ITU terms, mount their directory read-only and set RF_CRC_ITU_MAP_DIR=/itu-maps. Required filenames (case sensitive): DN50.TXT, N050.TXT, T_Annual.TXT, surfwv_50_fixed.txt. See upstream https://github.com/ic-crc/crc-covlib and https://www.itu.int/en/Pages/copyright.aspx. Do not commit or distribute these maps. Restart to change configuration. A configured but incomplete map set causes the upstream loader to fail rather than report success; its existing exception handler prints the error and returns None. Map loading is not proof of dataset authenticity or accuracy.

This modifies the vendored Python loader only; the Dockerfile copies that loader into the runtime image. Rebuild before testing the change in Docker. No native C++ changes. The upstream minimal installer is about 3.5 MB; larger helper datasets are not needed for this feature. No automatic download is provided.
