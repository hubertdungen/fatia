// Dados exclusivamente fictícios, origens e perfis isolados, sem tráfego externo.
// NODE_PATH=~/Despensa/node_modules node test_drafts.js [diretório-de-evidência]
const {chromium}=require('playwright-core');
const assert=require('assert'),fs=require('fs'),os=require('os'),path=require('path');
const {spawn}=require('child_process');
const out=process.argv[2]||fs.mkdtempSync(path.join(os.tmpdir(),'fatia-draft-proof-'));
fs.mkdirSync(out,{recursive:true});
(async()=>{
 const port=await new Promise(resolve=>{const s=require('net').createServer();s.listen(0,'127.0.0.1',()=>{const p=s.address().port;s.close(()=>resolve(p));});});
 const srv=spawn('python3',['-m','http.server',String(port),'--bind','127.0.0.1'],{cwd:__dirname,stdio:'ignore'});
 let browser;
 try{
 browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
 const make=async host=>{
  const ctx=await browser.newContext({locale:'pt-PT',acceptDownloads:true});
  await ctx.route('**/*',r=>new URL(r.request().url()).port===String(port)&&!r.request().url().includes('/api/')?r.continue():r.abort());
  const p=await ctx.newPage();p.on('pageerror',e=>{throw e;});p.on('dialog',d=>d.dismiss());
  await p.goto(`http://${host}:${port}`);await p.waitForTimeout(600);
  await p.evaluate(()=>{el('lic_ok').checked=true;aceitarLicenca();});
  return p;
 };
 await new Promise(r=>setTimeout(r,400));
 const a=await make('127.0.0.1'),b=await make('localhost');
 await a.evaluate(()=>{const d=draftBundle(true);draftValidate(d);draftValidate({...d,drafts:Array.from({length:60},(_,i)=>({...d.drafts[0],id:'limit-'+i}))});}); // mesas de fábrica de 8 colunas

 await a.evaluate(()=>{
   const canvas=document.createElement('canvas');canvas.width=240;canvas.height=70;
   const c=canvas.getContext('2d');c.fillStyle='#153a4a';c.fillRect(0,0,240,70);c.fillStyle='white';c.font='bold 22px sans-serif';c.fillText('MARCA FICTÍCIA',15,43);LOGO=canvas.toDataURL();
   el('b_on').checked=true;el('b_nome').value='Oficina Fictícia';el('b_contacto').value='teste@example.invalid';
   el('s_tax_rate').value='23';el('s_margem').value='41';el('s_kwh').value='0.37';
   custom.push({n:'Máquina Fictícia X',p:900,kw:0.5,h:4000});drawPrinters();
   el('j_cliente').value='Cliente Fictício A & "Exemplo"';el('j_projeto').value='Protótipo Alfa';
   mesas=[[123,'2h15','','Máquina Fictícia X',true,[],3,[],'Mesa Alfa']];drawMesas();
   MODELOS=[{n:'Modelo Alfa',t:'1h00',f:'2.75'}];drawModelos();calc();
   FO={dia:'20270101',seq:'777'};calc();guardaEstado();
   novaAba();el('j_cliente').value='Cliente Fictício B';el('j_projeto').value='Protótipo Beta';
   mesas=[[45,'0h45','',el('s_printer').value,true,[],2,[],'Mesa Beta']];drawMesas();
   el('j_manual').value='1h15';calc();FO={dia:'20270101',seq:'778'};calc();
 });
 await a.waitForTimeout(700);
 // Exportação real pelo diálogo e download.
 await a.evaluate(()=>draftExport());
 const downloadPromise=a.waitForEvent('download');await a.locator('#draft_dialog button').filter({hasText:'Confirmar'}).click();
 const download=await downloadPromise;await download.saveAs(path.join(out,'transferencia.json'));
 const packet=JSON.parse(fs.readFileSync(path.join(out,'transferencia.json'),'utf8'));
 // Selecionar apenas um também produz um pacote válido.
 await a.evaluate(()=>{draftExport();el('draft_rows').querySelector('input').checked=false;});
 const singlePromise=a.waitForEvent('download');await a.locator('#draft_dialog button').filter({hasText:'Confirmar'}).click();
 const single=await singlePromise;await single.saveAs(path.join(out,'um-rascunho.json'));
 assert.equal(JSON.parse(fs.readFileSync(path.join(out,'um-rascunho.json'),'utf8')).drafts.length,1);

 await a.evaluate(()=>draftValidate(draftBundle(true)));
 await b.evaluate(()=>{el('s_tax_rate').value='7';el('s_margem').value='2';el('s_kwh').value='5';el('b_nome').value='Marca do destino';el('j_cliente').value='Existente destino';calc();guardaEstado();});
 await b.waitForTimeout(700);
 const photo=p=>p.evaluate(()=>JSON.stringify({state:estado(),storage:{...localStorage},fields:draftReadFields(),logo:LOGO}));
 const before=await photo(b);
 await b.evaluate(packet=>{draftPreview(packet,'import');draftCancel();},packet);
 assert.equal(await photo(b),before,'cancelar mudou estado');
 // Esquemas, custos e conteúdos executáveis devem falhar antes da pré-visualização.
 for(const mutation of [
  d=>d.version=9,d=>d.drafts.push(d.drafts[0]),d=>d.drafts[0].context.fields.s_margem='NaN',
  d=>d.drafts[0].job.mesas[0][0]=-1,d=>d.drafts[0].context.printers[0].n='<img src=x onerror=alert(1)>',
  d=>d.drafts[0].context.fields.token='segredo',d=>d.drafts[0].job.j_manual='abc'
 ]){
  const invalid=JSON.parse(JSON.stringify(packet));mutation(invalid);
  const rejected=await b.evaluate(data=>{try{draftValidate(data);return false;}catch(_){return true;}},invalid);
  assert(rejected,'esquema inválido aceite');assert.equal(await photo(b),before);
 }
 // Escolher ficheiro inválido não agenda gravações do formulário.
 fs.writeFileSync(path.join(out,'invalido.json'),'{inválido');
 await b.locator('#draft_file').setInputFiles(path.join(out,'invalido.json'));await b.waitForTimeout(700);
 assert.equal(await photo(b),before,'ficheiro inválido alterou armazenamento');
 fs.writeFileSync(path.join(out,'grande.json'),Buffer.alloc(8*1024*1024+1,32));
 await b.locator('#draft_file').setInputFiles(path.join(out,'grande.json'));await b.waitForTimeout(100);
 assert.equal(await photo(b),before,'ficheiro demasiado grande alterou estado');
 fs.rmSync(path.join(out,'grande.json'));
 await b.evaluate(data=>{
  const original=Storage.prototype.setItem;
  try{Storage.prototype.setItem=()=>{throw Error('QuotaExceededError de teste');};draftPreview(data,'import');draftConfirm();}
  finally{Storage.prototype.setItem=original;draftCancel();}
 },packet);
 assert.equal(await photo(b),before,'armazenamento cheio alterou estado');
 const mismatch=JSON.parse(JSON.stringify(packet));mismatch.drafts[0].job.total+=1;
 await b.evaluate(data=>{draftPreview(data,'import');draftConfirm();draftCancel();},mismatch);
 assert.equal(await photo(b),before,'total inválido mudou estado');
 const invalid=JSON.parse(JSON.stringify(packet));invalid.drafts[0].context.logo='https://externo.invalid/x.png';
 await b.evaluate(data=>{try{draftValidate(data);throw Error('ACCEPTED');}catch(e){if(e.message==='ACCEPTED') throw e;}},invalid);
 assert.equal(await photo(b),before,'erro mudou estado');
 // Uma leitura remota iniciada antes da importação não pode apagar as novas abas.
 await b.evaluate(()=>{
  window.originalApi=apiMemoria;MEM.user='conta-ficticia';
  apiMemoria=()=>new Promise(resolve=>window.finishRemote=resolve);
  window.pendingRemote=carregarMemoriaRemota(true);
 });
 await b.locator('#draft_file').setInputFiles(path.join(out,'transferencia.json'));
 await b.locator('#draft_dialog button').filter({hasText:'Confirmar'}).click();
 await b.evaluate(async()=>{finishRemote({state:{ultimo:{j_cliente:'NÃO CARREGAR'}}});await pendingRemote;apiMemoria=originalApi;});

 const err=await b.locator('#draft_error').textContent();assert.equal(err,'','importação: '+err);
 assert.equal(await b.evaluate(()=>ABAS.length),3);
 assert.equal(await b.evaluate(()=>el('j_cliente').value),'Existente destino');
 const after=await photo(b);
 await b.evaluate(data=>{draftPreview(data,'import');draftConfirm();draftCancel();},packet);
 assert.equal(await photo(b),after,'repetição mudou estado');
 assert.equal(await b.evaluate(()=>guardarMemoriaRemota(true)),false,'importação permitiu escrita remota');
 for(let i=0;i<2;i++){
  await a.evaluate(i=>mudaAba(i),i);await b.evaluate(i=>mudaAba(i+1),i);
  const facts=p=>p.evaluate(()=>({job:draftJob(),total:LAST.totalCli,pdf:el('printable').innerHTML,fields:draftReadFields()}));
  const src=await facts(a),dest=await facts(b);
  assert.equal(await b.evaluate(()=>window.PWN),undefined);
  assert.deepStrictEqual(dest.job,src.job,'trabalho alterado '+i);assert.equal(dest.total,src.total);
  assert.equal(dest.pdf,src.pdf,'PDF alterado '+i);
  await b.evaluate(async()=>{window.print=()=>{};MARCA_BLOQUEADA=true;await imprimirPDF();});

  if(i===0){await b.evaluate(()=>drawMesas());assert.equal(await b.locator('#tbl_mesas select').first().inputValue(),'Máquina Fictícia X','máquina capturada ausente após redesenho');}
  assert.equal(dest.fields.s_margem,'2','definições destino mudaram');
  for(const [p,tag] of [[a,'origem'],[b,'destino']]){
   await p.emulateMedia({media:'print'});await p.pdf({path:path.join(out,`${tag}-${i+1}.pdf`),printBackground:true,preferCSSPageSize:true});await p.emulateMedia({media:'screen'});
  }
 }
 await b.reload();await b.waitForTimeout(600);
 assert.equal(await b.evaluate(()=>ABAS.length),3,'persistência perdeu abas');
 await b.evaluate(()=>mudaAba(1));assert.equal(await b.evaluate(()=>LAST.totalCli),packet.drafts[0].job.total);
 await b.evaluate(()=>{el('j_manual').value='3h00';calc();});assert.notEqual(await b.evaluate(()=>LAST.totalCli),packet.drafts[0].job.total,'rascunho não editável');
 await b.evaluate(()=>mudaAba(0));assert.equal(await b.evaluate(()=>el('j_cliente').value),'Existente destino');
 await b.setViewportSize({width:390,height:844});await b.evaluate(()=>draftExport());await b.screenshot({path:path.join(out,'preview-movel.png')});
 await b.evaluate(()=>draftCancel());
 const attack=JSON.parse(JSON.stringify(packet));attack.drafts[1].id='attack-test';
 attack.drafts[1].job.j_acab_titulo='<img src=x onerror="window.PWN=1">';
 attack.drafts[1].job.j_acab_mao='<img src=x onerror="window.PWN=1">';
 await b.evaluate(data=>{draftPreview({...data,drafts:[data.drafts[1]]},'import');draftConfirm();mudaAba(ABAS.length-1);},attack);
 await b.waitForTimeout(200);assert.equal(await b.evaluate(()=>window.PWN),undefined,'XSS em acabamento');
 // Trabalho só de modelação, sem mesas, e tempo em minutos preservado literalmente.
 await a.evaluate(()=>{novaAba();mesas=[];MODELOS=[{n:'Só modelação',t:'60',f:'2'}];el('j_manual').value='150';drawMesas();drawModelos();calc();});
 const emptyBefore=await photo(a);await a.evaluate(()=>draftBundle(true));assert.equal(await photo(a),emptyBefore,'exportar alterou aba nativa sem mesas');
 const empty=await a.evaluate(()=>draftBundle(false));
 await b.evaluate(data=>{draftPreview(data,'import');draftConfirm();if(el('draft_error').textContent) throw Error(el('draft_error').textContent);mudaAba(ABAS.length-1);},empty);
 assert.deepStrictEqual(await b.evaluate(()=>mesas),[],'mesa vazia inventada na importação');
 assert.equal(await b.evaluate(()=>el('j_manual').value),'150','tempo literal foi alterado');
 await a.evaluate(()=>{ABAS.pop();ABA=1;jobRepor(ABAS[1].job);});
 // Compatibilidade com aba antiga, sem número de folha guardado.
 await a.evaluate(()=>{delete ABAS[0].job.folha;draftValidate(draftBundle(true));});
 // Taxas alteradas depois de deixar uma aba: a exportação recalcula as inativas.
 await a.evaluate(()=>{mudaAba(1);el('s_margem').value='90';calc();});
 const changed=await a.evaluate(()=>draftBundle(true));
 assert.notEqual(changed.drafts[0].job.total,packet.drafts[0].job.total);
 await a.evaluate(data=>{draftPreview(data,'import');draftConfirm();if(el('draft_error').textContent) throw Error(el('draft_error').textContent);}, {...changed,drafts:changed.drafts.map(d=>({...d,id:'copia-'+d.id}))});
 fs.writeFileSync(path.join(out,'exemplo-rascunhos.json'),JSON.stringify(packet,null,2));
 console.log('PASS: duas origens/perfis, duas propostas, totais/PDF/identidade/abas, cancelar, duplicados, inválido, persistência, edição. Evidência:',out);
 }finally{if(browser) await browser.close();srv.kill();}
})().catch(e=>{console.error(e);process.exit(1);});
