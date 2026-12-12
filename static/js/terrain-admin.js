document.getElementById('managedTerrainUpload').addEventListener('submit', async function(event) {
   event.preventDefault();
   const form = event.currentTarget, file = form.querySelector('input[type=file]').files[0], token = form.querySelector('input[type=password]'), message = document.getElementById('managedTerrainMessage'), button = form.querySelector('button');
   button.disabled = true;
   try {
     const response = await fetch('/api/terrain/upload', {method:'POST', headers:{'Content-Type':'application/octet-stream', Authorization:'Bearer '+token.value}, body:file});
     const result = await response.json();
     message.textContent = response.ok ? (result.restart_required ? 'Upload staged. Restart the container in Dockge to prepare and activate terrain.' : 'Terrain uploaded.') : (result.error || 'Upload failed');
   } catch (error) { message.textContent = 'Upload failed: '+error.message; }
   finally { token.value = ''; button.disabled = false; }
 });
