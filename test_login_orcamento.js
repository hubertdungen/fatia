// Regressão: entrar a meio de um orçamento não mexe em itens, preços, margens, IVA nem totais,
// e não escreve por cima da memória/marca do servidor. Precisa do playwright-core:
//   NODE_PATH=~/Despensa/node_modules node test_login_orcamento.js [pasta-para-os-pdf] [logo.txt]
const {chromium}=require('playwright-core');
const {spawn}=require('child_process');
const fs=require('fs'), os=require('os'), path=require('path'), assert=require('assert');
const saida=process.argv[2];
const LOGO=process.argv[3]?fs.readFileSync(process.argv[3],'utf8').trim()
  :'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhWpMIQAAAABJRU5ErkJggg==';
const espera=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
  const dados=fs.mkdtempSync(path.join(os.tmpdir(),'fatia-')), porta=20000+Math.floor(Math.random()*20000);
  const nada='http://127.0.0.1:1';
  const srv=spawn('python3',['server.py','--host','127.0.0.1','--port',String(porta),'--data-dir',dados],{cwd:__dirname,stdio:'ignore',
    env:{...process.env,PAVILION_AUTHELIA_URL:nada,FATIA_BOBINA_URL:nada,FATIA_GIRO_URL:nada,
         PAVILION_SSO_TOKEN_FILE:dados+'/sem',FATIA_PLATAFORMA_TOKEN:dados+'/plat',FATIA_ALLOW_SIGNUP:'1'}});
  const base=`http://127.0.0.1:${porta}`;
  const cred={username:'hubert',password:'segredo-de-teste-123'};
  let browser;
  try{
    for(let i=0;i<100;i++){ try{ await fetch(base+'/api/health'); break; }catch(_){ await espera(100); } }
    const api=async(p,method,body,cookie)=>{
      const r=await fetch(base+'/api/'+p,{method,headers:{'Content-Type':'application/json',...(cookie?{Cookie:cookie}:{})},body:body&&JSON.stringify(body)});
      return {st:r.status,d:await r.json(),cookie:(r.headers.get('set-cookie')||'').split(';')[0]};
    };
    const {cookie}=await api('auth/register','POST',cred);
    const marca={on:true,logo:LOGO,qrs:[],nome:'Marca do servidor',slogan:'Exemplo fictício',nif:'000000000',contacto:'exemplo@example.invalid',morada:'Rua Fictícia 1',site:'example.invalid'};
    await api('marca','POST',{marca});
    /* a memória do servidor traz outras definições: se entrar, os totais mudam */
    const velho={versao:'x',ultimo:{iva:23,margem:5,j_cliente:'Cliente antigo',j_projeto:'Projeto antigo'}};
    await api('state','PUT',{state:velho},cookie);
    const servidor=async()=>JSON.stringify([(await api('state','GET',null,cookie)).d.state,(await api('marca','GET')).d.marca]);
    const antes=await servidor();

    browser=await chromium.launch({executablePath:process.env.CHROME||undefined});
    for(const [onde,headers] of [['publico',{'X-Fatia-Public':'1'}],['casa',{}]]){
      const ctx=await browser.newContext({extraHTTPHeaders:headers,locale:'pt-PT'});
      const page=await ctx.newPage(), erros=[];
      page.on('pageerror',e=>erros.push(e.message));
      page.on('dialog',d=>d.dismiss());
      await page.goto(base); await page.waitForFunction(()=>MEM.online); await espera(800);
      /* definições deste aparelho (diferentes das do servidor) e um orçamento a meio */
      await page.evaluate(()=>{
        const muda=(id,v)=>{ if(el(id)) el(id).value=v; };
        const nums=S_NUM.filter(k=>/iva|margem|lucro|kwh|hora|mao/i.test(k));
        nums.forEach(k=>muda('s_'+k,String((+el('s_'+k).value||0)+7)));
        muda('j_cliente','Cliente Fictício'); muda('j_projeto','Peça de exemplo'); muda('j_pecas','3');
        mesas[0][0]=180; mesas[0][1]='4h30'; drawMesas(); calc(); guardaEstado();
      });
      await espera(900);
      const foto=()=>page.evaluate(()=>{ const e=estado(); delete e.abas; delete e.aba; delete e.marca;   /* a marca é o que se vai buscar */
        return {estado:JSON.stringify(e), total:LAST.totalCli, mesas:JSON.stringify(mesas.map(normMesa)), abas:ABAS.length}; });
      const a=await foto();
      assert(a.total>0,'sem total');
      await page.evaluate(c=>{ el('mem_user').value=c.username; el('mem_pass').value=c.password; return entrarMemoria(); },cred);
      await espera(2500);
      assert.deepStrictEqual(await foto(),a,onde+': o orçamento mudou ao entrar');
      assert.strictEqual(await servidor(),antes,onde+': o servidor foi reescrito ao entrar');
      await page.reload(); await page.waitForFunction(()=>MEM.user==='hubert'); await espera(2500);
      const b=await foto();
      assert.strictEqual(b.total,a.total,onde+': o total mudou ao recarregar');
      assert.strictEqual(b.mesas,a.mesas,onde+': os itens mudaram ao recarregar');
      assert.strictEqual(await servidor(),antes,onde+': o servidor foi reescrito ao recarregar');
      assert(await page.evaluate(()=>!!LOGO),onde+': sem logótipo');
      if(saida){
        await page.evaluate(()=>{ window.print=()=>{}; return imprimirPDF(); });
        await page.emulateMedia({media:'print'});
        await page.pdf({path:path.join(saida,`fatia-exemplo-${onde}.pdf`),preferCSSPageSize:true,printBackground:true});
        console.log(onde,'total',a.total.toFixed(2));
      }
      assert.deepStrictEqual(erros,[]);
      await ctx.close();
    }
    /* só mão de obra e km, sem nome nem peças, também é um orçamento a meio */
    const c2=await browser.newContext({extraHTTPHeaders:{'X-Fatia-Public':'1'}}), p2=await c2.newPage();
    await p2.goto(base); await p2.waitForFunction(()=>MEM.online); await espera(800);
    await p2.evaluate(c=>{ novaAba(); el('j_manual').value='6h00'; el('j_km').value='40'; calc();
      el('mem_user').value=c.username; el('mem_pass').value=c.password; return entrarMemoria(); },cred);
    await espera(2500);
    assert.strictEqual(await p2.evaluate(()=>el('j_manual').value),'6h00','só mão de obra: perdeu-se ao entrar');
    assert.strictEqual(await servidor(),antes,'só mão de obra: o servidor foi reescrito');
    assert((await p2.evaluate(()=>el('b_memoria').textContent)).includes('⏸'),'pausa sem aviso');
    await c2.close();
    /* aparelho novo (só o exemplo de fábrica): entrar tem de carregar a memória do servidor */
    const ctx=await browser.newContext({extraHTTPHeaders:{'X-Fatia-Public':'1'}}), page=await ctx.newPage();
    await page.goto(base); await page.waitForFunction(()=>MEM.online); await espera(800);
    await page.evaluate(c=>{ el('mem_user').value=c.username; el('mem_pass').value=c.password; return entrarMemoria(); },cred);
    await espera(800);
    assert.strictEqual(await page.evaluate(()=>el('j_cliente').value),'Cliente antigo','aparelho novo: a memória não carregou');
    await ctx.close();
    console.log('ok');
  }finally{ if(browser) await browser.close(); srv.kill(); fs.rmSync(dados,{recursive:true,force:true}); }
})().catch(e=>{ console.error(e.message||e); process.exit(1); });
