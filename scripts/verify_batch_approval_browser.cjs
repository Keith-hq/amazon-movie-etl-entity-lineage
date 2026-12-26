// Read approved files in an isolated browser; never write project labels.
const fs=require('fs'),path=require('path'),os=require('os'),crypto=require('crypto');
const {chromium}=require(path.join(os.homedir(),'.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright'));
(async()=>{
 const approval=JSON.parse(fs.readFileSync('reports/review/batch_approval.json','utf8'));
 const browser=await chromium.launch({channel:'msedge',headless:true});
 try{
  const page=await browser.newPage(),errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  const response=await page.goto('http://127.0.0.1:8766/index.html');
  if(response.status()!==200)throw Error('Review site unavailable');
  const notice=await page.locator('#batchApproval').innerText();
  if(!notice.includes('电影 101 对')||!notice.includes('人物 107 对'))throw Error('Approval status missing');
  const checks=[];
  for(const kind of ['movie','person']){
   const item=approval.entities[kind];
   await page.locator('#kind').selectOption(kind);
   await page.locator('#import').setInputFiles(path.resolve(item.file));
   await page.waitForFunction(n=>document.querySelector('#status').textContent.includes('已载入 '+n+' 对'),item.metrics.pairs);
   const event=page.waitForEvent('download');await page.locator('#export').click();
   const download=await event,stream=await download.createReadStream(),chunks=[];
   for await(const chunk of stream)chunks.push(chunk);
   const rows=Buffer.concat(chunks).toString('utf8').trim().split('\n').map(JSON.parse);
   const labels=rows.filter(r=>typeof r.label==='boolean');
   if(labels.length!==item.metrics.pairs)throw Error('Label count changed in browser');
   for(const r of labels){
    if(r.human_approval_id!==approval.approval_id||r.human_approval_statement!==approval.statement
       ||r.review_confirmation_mode!=='explicit_batch_acceptance'
       ||r.annotation_entry_method!=='agent_transcription_of_explicit_user_batch_acceptance')
     throw Error('Batch approval provenance lost on export');
   }
   if(rows.some(r=>r.evaluation_role==='development_example'&&r.label!==null))throw Error('Development example labelled');
   const served=await page.request.get('http://127.0.0.1:8766/'+kind+'_pairs.jsonl');
   if(served.status()!==200||crypto.createHash('sha256').update(await served.body()).digest('hex')!==item.sha256)
     throw Error('Official download differs from the approved file');
   checks.push({entity:kind,approved:labels.length,served_hash_matches:true,provenance_roundtrip:true});
  }
  if(errors.length)throw Error(errors.join('; '));
  const result={passed:true,generated_at:new Date().toISOString(),approval_id:approval.approval_id,
                checks,project_labels_written:false,site_http_status:200};
  fs.writeFileSync('reports/review/batch_approval_browser.json',JSON.stringify(result,null,2));
  console.log(JSON.stringify(result));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});
