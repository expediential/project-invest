"""Keep long-lived dashboard tabs on the running release without losing form edits."""
import os

from project_invest.services.releases import REVISION, SHA


def release_id():
    value = os.getenv(REVISION, "")
    return value[:12] if SHA.fullmatch(value) else None


def release_page(html):
    revision = release_id()
    if not revision:
        return html
    return html.replace("</html>", SCRIPT.replace("__REVISION__", revision) + "</html>")


SCRIPT = """
<script>
(()=>{
  const current='__REVISION__';
  let edited=false, checking=false;
  document.addEventListener('input',e=>{if(e.target.matches('input,textarea,select'))edited=true;});
  async function checkRelease(){
    if(document.hidden||checking)return;
    checking=true;
    try{
      const response=await fetch('/api/runtime/release',{cache:'no-store',signal:AbortSignal.timeout(8000)});
      if(!response.ok)return;
      const {revision}=await response.json();
      if(!revision||current===revision)return;
      clearInterval(timer);
      document.removeEventListener('visibilitychange',checkRelease);
      if(!edited){location.reload();return;}
      const button=document.createElement('button');
      button.type='button';
      button.textContent='Update ready · Reload dashboard';
      button.style.cssText='position:fixed;bottom:1rem;right:1rem;z-index:9999;background:#ddfb88;color:#141316;border:0;border-radius:10px;padding:14px;cursor:pointer';
      button.onclick=()=>location.reload();
      document.body.append(button);
    }catch{}finally{checking=false;}
  }
  const timer=setInterval(checkRelease,30000);
  document.addEventListener('visibilitychange',checkRelease);
})();
</script>
"""
