/* Transferência local de rascunhos. Nunca aplica definições à oficina.
   O contexto entra apenas durante o cálculo síncrono e é reposto em finally. */
const DRAFT_MAX=8*1024*1024;
let DRAFT_PENDING=null, DRAFT_BACKUP=null;
const draftClone=x=>JSON.parse(JSON.stringify(x));
const draftActive=()=>ABAS[ABA]&&ABAS[ABA].draft;
const draftFields=()=>[...S_NUM.map(k=>'s_'+k),...B_TXT.map(k=>'b_'+k),...PAC_CHK,
  's_printer','s_tax_on','s_tax_preset','s_tax_nome','s_tax_modo','s_tax_arred','b_on','q_on','f_on'];
function draftReadFields(){
  return Object.fromEntries(draftFields().map(k=>[k,el(k).type==='checkbox'?el(k).checked:el(k).value]));
}
function draftWriteFields(fields){
  Object.entries(fields).forEach(([k,v])=>{
    const e=el(k);
    if(e.type==='checkbox') e.checked=v;
    else {
      if(e.tagName==='SELECT' && ![...e.options].some(o=>o.value===v)) e.add(new Option(v,v));
      e.value=v;
    }
  });
}
function draftContext(job=jobSnapshot()){
  const names=[...new Set([el('s_fil_nome').value,...job.mesas.flatMap(m=>m[5]||[])])];
  return draftClone({fields:draftReadFields(),logo:LOGO,qrs:QRS,
    fils:names.map(n=>filInfo(n)||filDefault()).map(f=>({n:f.n,kg:f.kg,portes:f.portes})),
    printers:todasImp().map(m=>({n:m.n,p:m.p,kw:m.kw,h:m.h})),
    portes,transp:TRANSP,idioma:IDIOMA});
}
function draftWithContext(context,fn){
  if(!context) return fn();
  const saved={fields:draftReadFields(),logo:LOGO,qrs:QRS,fils:FILS,custom,portes,
    printers:PRINTERS.slice(),transp:{...TRANSP},idioma:IDIOMA};
  const selects=draftFields().filter(k=>el(k).tagName==='SELECT').map(k=>[k,el(k).innerHTML]);
  try{
    draftWriteFields(context.fields); LOGO=context.logo; QRS=context.qrs;
    FILS=context.fils; custom=context.printers; PRINTERS.length=0;
    portes=context.portes; Object.assign(TRANSP,context.transp); IDIOMA=context.idioma;
    return fn();
  }finally{
    selects.forEach(([k,h])=>el(k).innerHTML=h);
    draftWriteFields(saved.fields); LOGO=saved.logo; QRS=saved.qrs;
    FILS=saved.fils; custom=saved.custom; PRINTERS.push(...saved.printers);
    portes=saved.portes; Object.assign(TRANSP,saved.transp); IDIOMA=saved.idioma;
  }
}
function drawMesas(){return draftWithContext(draftActive()&&draftActive().context,()=>drawMesasBase());}
function calc(){ return draftWithContext(draftActive()&&draftActive().context,()=>calcBase()); }
function jobRepor(j){return draftWithContext(draftActive()&&draftActive().context,()=>jobReporBase(j));}
function draftCompute(job,context){
  const saved={abas:ABAS,aba:ABA,job:jobSnapshot(),mesas,modelos:MODELOS,baixas:BAIXAS,
    snap:BOB_SNAP,portesBob:PORTES_BOB,blocos:BLOCOS};
  try{
    ABAS=[{id:'validation',job,draft:{context}}];ABA=0;jobRepor(job);
    return draftJob();
  }finally{
    ABAS=saved.abas;ABA=saved.aba;jobRepor(saved.job);
    mesas=saved.mesas;MODELOS=saved.modelos;BAIXAS=saved.baixas;
    BOB_SNAP=saved.snap;PORTES_BOB=saved.portesBob;BLOCOS=saved.blocos;
    J_VAL.forEach(k=>el(k).value=saved.job[k]);J_CHK.forEach(k=>el(k).checked=saved.job[k]);
    draftWithContext(draftActive()&&draftActive().context,()=>{drawMesas();drawModelos();calc();});
    J_VAL.forEach(k=>el(k).value=saved.job[k]);
  }
}
function draftJob(){
  const j=jobSnapshot();j.mesas=j.mesas.map(normMesa);
  /* IDs de registo, baixas e referências de stock pertencem ao aparelho de origem. */
  return Object.fromEntries([...J_VAL,...J_CHK,'mesas','modelos','blocos','total','folha'].map(k=>[k,draftClone(j[k])]));
}
function draftBundle(all){
  const current=ABA, out=[];
  /* Sem mudar abas/DOM: o trabalho inativo já contém os seus campos e itens. */
  ABAS.forEach((a,i)=>{
    if(!all && i!==current) return;
    let job=i===current?draftJob():Object.fromEntries([...J_VAL,...J_CHK,'mesas','modelos','blocos','total','folha'].map(k=>[k,draftClone(a.job[k]??(J_VAL.includes(k)?el(k).defaultValue:J_CHK.includes(k)?el(k).defaultChecked:k==='folha'?null:k==='total'?0:k==='blocos'?{mod:true,imp:true,pos:true}:[]))]));
    job.mesas=job.mesas.map(normMesa);
    const d=a.draft;
    const context=d?draftClone(d.context):draftContext(job);
    if(i!==current) job=draftCompute(job,context);
    out.push({id:d?d.source:a.id,job,context});
  });
  return {format:'fatia-drafts',version:1,drafts:out};
}
/* Esquema fechado: só propriedades conhecidas, valores finitos e limites antes de
   tocar no estado. Imagens raster locais, nunca URLs/HTML/SVG executável. */
function draftValidate(data){
  const bad=()=>{throw new Error('Ficheiro de rascunhos inválido ou incompatível.');};
  const obj=(v,keys)=>{if(!v||Array.isArray(v)||typeof v!=='object'||Object.keys(v).sort().join('|')!==keys.slice().sort().join('|')) bad();};
  const str=(v,max=4000)=>{if(typeof v!=='string'||v.length>max||/[\u0000-\u0008]/.test(v)) bad();};
  const plain=v=>{str(v);if(/[<>]/.test(v)) bad();};
  const num=v=>{if(typeof v!=='number'||!Number.isFinite(v)||Math.abs(v)>1e12) bad();};
  const numeric=(v,min=0,integer=false)=>{
    if(v==='') return;
    if((typeof v!=='number'&&typeof v!=='string')||!/^[-+]?(?:\d+\.?\d*|\.\d+)$/.test(String(v))||!Number.isFinite(+v)||+v<min||Math.abs(+v)>1e12||(integer&&!Number.isInteger(+v))) bad();
  };
  const duration=v=>{if(typeof v!=='string'&&typeof v!=='number') bad();if(v!==''&&!/^\d+(?:[.,]\d+|h\s*\d{0,2}|:\d{1,2})?$/.test(String(v).trim())) bad();};
  const scalar=v=>{if(typeof v==='number') num(v); else str(v,200);};
  const bool=v=>{if(typeof v!=='boolean') bad();};
  const list=(a,fn,max=200)=>{if(!Array.isArray(a)||a.length>max) bad();a.forEach(fn);};
  const image=v=>{str(v,3*1024*1024);if(v&&!/^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/]+=*$/.test(v)) bad();};
  const tree=(v,depth=0)=>{
    if(depth>8) bad();
    if(Array.isArray(v)) return list(v,x=>tree(x,depth+1));
    if(v&&typeof v==='object') {if(Object.keys(v).length>30) bad();Object.entries(v).forEach(([k,x])=>{if(!/^[a-z_]+$/i.test(k)||['__proto__','constructor','prototype'].includes(k)) bad();tree(x,depth+1);});}
    else if(typeof v==='number') num(v); else str(v);
  };
  obj(data,['format','version','drafts']);
  if(data.format!=='fatia-drafts'||data.version!==1||new TextEncoder().encode(JSON.stringify(data)).length>DRAFT_MAX) bad();
  if(!Array.isArray(data.drafts)||!data.drafts.length||data.drafts.length>60) bad();
  const ids=new Set();
  data.drafts.forEach(d=>{
    obj(d,['id','job','context']);str(d.id,100);if(!d.id||ids.has(d.id)) bad();ids.add(d.id);
    const j=d.job,c=d.context;
    obj(j,[...J_VAL,...J_CHK,'mesas','modelos','blocos','total','folha']);
    J_VAL.forEach(k=>{str(j[k]);const e=el(k);if(e.type==='number') numeric(j[k],e.min===''?-1e12:+e.min);});['j_manual','j_pol','j_pint'].forEach(k=>duration(j[k]));J_CHK.forEach(k=>bool(j[k]));num(j.total);
    if(j.folha!==null){obj(j.folha,['dia','seq']);str(j.folha.dia,8);str(j.folha.seq,12);if(!/^\d{8}$/.test(j.folha.dia)||!/^\d+$/.test(j.folha.seq)) bad();}
    obj(j.blocos,['mod','imp','pos']);Object.values(j.blocos).forEach(bool);
    list(j.mesas,m=>{
      if(!Array.isArray(m)||m.length!==9) bad();
      numeric(m[0]);duration(m[1]);numeric(m[2]);numeric(m[6],0,true);str(m[3],200);bool(m[4]);
      list(m[5],n=>str(n,200),30);list(m[7],n=>{if(n!==null){num(n);if(n<0) bad();}},30);str(m[8]);
    });
    list(j.modelos,m=>{obj(m,['n','t','f']);Object.values(m).forEach(v=>str(v));duration(m.t);numeric(m.f);});
    obj(c,['fields','logo','qrs','fils','printers','portes','transp','idioma']);
    obj(c.fields,draftFields());
    draftFields().forEach(k=>el(k).type==='checkbox'?bool(c.fields[k]):str(c.fields[k]));
    Object.entries(c.fields).forEach(([k,v])=>{if(typeof v==='string'&&!k.startsWith('b_')) plain(v);});
    Object.entries(c.fields).forEach(([k,v])=>{const e=el(k);if(e.type==='number') numeric(v,e.min===''?-1e12:+e.min);});
    image(c.logo);str(c.idioma,2);if(!I18N[c.idioma]) bad();
    list(c.qrs,q=>{obj(q,['t','u','img']);str(q.t);str(q.u);image(q.img);},20);
    list(c.fils,f=>{obj(f,['n','kg','portes']);str(f.n,200);plain(f.n);num(f.kg);num(f.portes);if(f.kg<0||f.portes<0) bad();});
    list(c.printers,p=>{obj(p,['n','p','kw','h']);str(p.n,200);plain(p.n);['p','kw','h'].forEach(k=>{num(p[k]);if(p[k]<0) bad();});},500);
    tree(c.portes);tree(c.transp);
    obj(c.transp,['atualizado','grupos']);str(c.transp.atualizado);
    list(c.transp.grupos,g=>{obj(g,['g','s']);plain(g.g);list(g.s,s=>{
      obj(s,['id','n','d','e']);['id','n','d'].forEach(k=>plain(s[k]));
      list(s.e,e=>{if(!Array.isArray(e)||e.length!==2) bad();e.forEach(num);});
    });});
    list(c.portes,p=>{if(!Array.isArray(p)||p.length!==2) bad();num(p[0]);num(p[1]);});
  });
  return draftClone(data);
}
function draftPreview(data,mode){
  DRAFT_PENDING={data:draftValidate(data),mode};
  const dialog=el('draft_dialog'), rows=el('draft_rows'); rows.replaceChildren();
  el('draft_title').textContent=mode==='import'?'Importar rascunhos como novas abas':'Exportar rascunhos';
  el('draft_note').textContent=mode==='import'
    ?'Confirma os rascunhos. Mantêm os preços e o cabeçalho de origem. A memória remota fica em pausa enquanto estas abas existirem. Duplicados são ignorados.'
    :'Escolhe um ou todos. O ficheiro contém os clientes e cabeçalhos selecionados: guarda-o em segurança.';
  DRAFT_PENDING.data.drafts.forEach((d,i)=>{
    const label=document.createElement('label');label.style.cssText='display:flex;gap:12px;padding:12px;border-bottom:1px solid var(--line)';
    const check=document.createElement('input');check.type='checkbox';check.checked=true;check.value=i;check.style.cssText='width:22px;height:22px;flex:none;margin:4px 0';
    const text=document.createElement('span');text.style.cssText='color:var(--txt);line-height:1.5;overflow-wrap:anywhere';text.textContent=`${d.job.j_cliente||'Sem cliente'} · ${d.job.j_projeto||'Sem título'} · ${eur(d.job.total)}`;
    label.append(check,text);rows.append(label);
  });
  el('draft_error').textContent='';dialog.showModal();
}
function draftExport(){try{draftPreview(draftBundle(true),'export');}catch(e){alert(e.message);}}
async function draftReadFile(e){
  const f=e.target.files[0];e.target.value='';if(!f) return;
  try{if(f.size>DRAFT_MAX) throw new Error('O ficheiro excede 8 MiB.');draftPreview(JSON.parse(await f.text()),'import');}
  catch(err){alert(err.message);}
}
function draftCancel(){DRAFT_PENDING=null;el('draft_dialog').close();}
function draftConfirm(){
  if(!DRAFT_PENDING) return;
  try{
    const {data,mode}=DRAFT_PENDING;
    const selected=[...el('draft_rows').querySelectorAll('input:checked')].map(e=>data.drafts[+e.value]);
    if(!selected.length) throw new Error('Seleciona pelo menos um rascunho.');
    if(mode==='export'){
      const packet=draftValidate({...data,drafts:selected});
      const url=URL.createObjectURL(new Blob([JSON.stringify(packet,null,2)],{type:'application/json'}));
      const a=document.createElement('a');a.href=url;a.download='fatia-rascunhos-v1.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
    }else{
      const incoming=selected.filter(d=>!ABAS.some(a=>a.id===d.id||(a.draft&&a.draft.source===d.id)));
      if(!incoming.length) throw new Error('Estes rascunhos já existem. Nenhuma aba foi alterada.');
      // Antes do commit local, calcular cada proposta sem gravar nem mudar abas.
      const prepared=incoming.map(d=>{
        const computed=draftCompute(d.job,d.context);
        if(Math.abs(computed.total-d.job.total)>0.000001) throw new Error('O total não coincide. Importação cancelada.');
        return {id:idAba(),job:d.job,draft:{source:d.id,context:d.context}};
      });
      if(ABAS.length+prepared.length>60) throw new Error('Limite de 60 abas. Fecha algumas antes de importar.');
      const next=estado();delete next.draft_backup;
      const backup=draftClone(next);next.draft_backup=backup;next.abas.push(...prepared);
      // Uma única escrita atómica; quota/armazenamento falhado não muda as abas.
      const key='fatia:ultimo';
      localStorage.setItem(key,JSON.stringify(next));
      clearTimeout(memT);DRAFT_BACKUP=backup;ABAS.push(...prepared);drawAbas();estadoMemoria();
    }
    draftCancel();
  }catch(e){el('draft_error').textContent=e.message;}
}
