function csrf(){return document.cookie.split('; ').find(x=>x.startsWith('rtrs_csrf='))?.split('=').slice(1).join('=')||''}
async function bind(formId, endpoint, resultId){
 const form=document.getElementById(formId), result=document.getElementById(resultId);
 form.addEventListener('submit',async e=>{e.preventDefault();const button=form.querySelector('button');button.disabled=true;button.textContent='Importing…';result.hidden=false;result.textContent='Processing records…';
  try{const response=await fetch(endpoint,{method:'POST',headers:{'X-CSRF-Token':decodeURIComponent(csrf())},body:new FormData(form)});const body=await response.json();if(!response.ok)throw new Error(body.detail||body.error?.message||'Import failed');result.textContent=JSON.stringify(body,null,2);form.reset();}
  catch(err){result.textContent=`Import failed: ${err.message}`;}finally{button.disabled=false;button.textContent=endpoint.includes('problems')?'Import problems':'Import traces';}
 });
}
async function bindDataset(){
 const form=document.getElementById('dataset-form'), result=document.getElementById('dataset-result');
 form.addEventListener('submit',async e=>{e.preventDefault();const button=form.querySelector('button');button.disabled=true;button.textContent='Verifying…';result.hidden=false;result.textContent='Validating manifest, records and SHA-256…';
  try{const response=await fetch('/api/v1/datasets/import',{method:'POST',headers:{'X-CSRF-Token':decodeURIComponent(csrf())},body:new FormData(form)});const body=await response.json();if(!response.ok)throw new Error(body.detail||'Dataset import failed');result.textContent=JSON.stringify(body,null,2);form.reset();await loadReleases();}
  catch(err){result.textContent=`Dataset import failed: ${err.message}`;}finally{button.disabled=false;button.textContent='Import dataset release';}
 });
}
async function loadReleases(){
 const target=document.getElementById('release-list');
 try{const response=await fetch('/api/v1/datasets/releases');if(!response.ok)throw new Error('Could not load release archive');const body=await response.json();
  if(!body.items.length){target.textContent='No archived releases yet.';return;}
  target.replaceChildren();body.items.forEach(item=>{const row=document.createElement('div');row.className='status-row';const left=document.createElement('span');left.textContent=`${item.dataset_name} ${item.dataset_version} · ${item.record_count} records`;const right=document.createElement('span');right.textContent=`${item.release_id.slice(0,12)} · ${item.content_sha256.slice(0,12)}… `;const download=document.createElement('a');download.href=`/api/v1/datasets/releases/${encodeURIComponent(item.release_id)}/export`;download.download='';download.textContent='Download';download.className='subtle-link';row.append(left,right,download);target.append(row);});
 }catch(err){target.textContent=err.message;}
}
document.addEventListener('DOMContentLoaded',()=>{bind('problem-form','/api/v1/imports/problems','problem-result');bind('trace-form','/api/v1/imports/traces','trace-result');bindDataset();loadReleases();document.getElementById('refresh-releases').addEventListener('click',loadReleases);});
