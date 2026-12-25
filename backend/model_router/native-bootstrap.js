// Native SPA navigation only. Chat DOM and styles are never replaced.
(() => {
  if(!window.__mirrorOperationFetch){
    window.__mirrorOperationFetch=true;
    const originalFetch=window.fetch;
    window.fetch=function(input,options){
      try{
        const request=input instanceof Request?input:null;
        const url=new URL(request?request.url:String(input),location.href);
        const method=String(options?.method||request?.method||'GET').toUpperCase();
        if(url.origin===location.origin&&method==='POST'&&/^\/(?:__codex-api|backend-api)\/(?:f\/)?conversation\/?$/.test(url.pathname)){
          const headers=new Headers(options?.headers||request?.headers);
          if(!headers.has('X-Mirror-Operation-ID')&&crypto?.getRandomValues){
            const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
            const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
            headers.set('X-Mirror-Operation-ID',[hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-'));
          }
          return originalFetch.call(this,input,{...options,headers});
        }
      }catch(_){}
      return originalFetch.call(this,input,options);
    };
  }
  const resume=document.currentScript?.getAttribute('data-resume');
  if(!resume||!/^[-a-f0-9]{36}$/.test(resume))return;
  history.replaceState(history.state,'','/');
  const observer=new MutationObserver(()=>{
    const anchor=[...document.querySelectorAll('a[href]')].find(a=>new URL(a.href,location.href).pathname==='/c/'+resume);
    if(anchor){observer.disconnect();anchor.click();return;}
    const picker=document.querySelector('button[aria-label="选择 ChatGPT 模型"],button[aria-label="Select ChatGPT model"]');
    if(picker&&!picker.disabled){
      observer.disconnect();
      history.pushState({...history.state,idx:(history.state?.idx||0)+1},'','/c/'+resume);
      dispatchEvent(new PopStateEvent('popstate',{state:history.state}));
    }
  });
  observer.observe(document.documentElement,{subtree:true,childList:true});
  setTimeout(()=>observer.disconnect(),30000);
})();
