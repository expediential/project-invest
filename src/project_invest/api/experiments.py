from datetime import date

from fastapi import HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, model_validator

from project_invest.api.atlas import PAGE as ATLAS_PAGE
from project_invest.domain.models import ResearchJob
from project_invest.services.experiments import ExperimentSpec
from project_invest.services.market_time import CALENDAR_SOURCES, CALENDAR_VERSION, sessions


class EquitySnapshotRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z0-9&.-]{1,30}\.NS$")
    start: date
    end: date

    @model_validator(mode="after")
    def range(self):
        if self.start >= self.end or (self.end-self.start).days > 366:
            raise ValueError("Snapshot must cover 1–366 days")
        list(sessions(self.start, self.end))
        return self


def install_experiment_routes(app, authorize):
    def engine(request):
        return request.app.state.experiments

    def access(request):
        authorize(request)
        if request.app.state.job_executor is None:
            raise HTTPException(503, "LOCAL-LITE is disabled")

    @app.get("/research", response_class=HTMLResponse)
    def page():
        return PAGE

    @app.get("/api/research/calendar")
    def calendar():
        return {"version": CALENDAR_VERSION, "covered_years": [2025], "sources": CALENDAR_SOURCES,
                "availability_assumption": "Equity daily close plus 15 minutes; crypto close plus 60 seconds in cross-market features"}

    @app.get("/api/atlas/datasets")
    def datasets(request: Request):
        return request.app.state.market_atlas.datasets()

    @app.post("/api/atlas/equity", status_code=202)
    def equity(payload: EquitySnapshotRequest, request: Request):
        access(request)
        job = ResearchJob(job_type="equity_ingestion", purpose="NSE snapshot " + payload.symbol,
                          experiment_config=payload.model_dump(mode="json"))
        request.app.state.container.storage.create_job(job)
        return job

    @app.post("/api/experiments", status_code=202)
    def submit(payload: ExperimentSpec, request: Request):
        access(request)
        try:
            return engine(request).submit(payload)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/experiments")
    def listing(request: Request, limit: int = Query(50, ge=1, le=100)):
        records = engine(request).list(limit)
        return [{key: value for key, value in record.items() if key != "result"} for record in records]

    @app.get("/api/experiments/compare")
    def compare(request: Request, left: str, right: str):
        try:
            a, b = engine(request).get(left), engine(request).get(right)
        except KeyError as exc:
            raise HTTPException(404, "Attempt not found") from exc
        same_data = a["specification"]["datasets"] == b["specification"]["datasets"]
        same_windows = all(a["specification"][k] == b["specification"][k] for k in ("start", "train_end", "validation_end", "end"))
        return {"left": a, "right": b, "same_data_and_windows": same_data and same_windows,
                "warning": "Compare only compatible data, windows, units and methods; no automatic winner is selected."}

    @app.get("/api/experiments/{attempt_id}")
    def detail(attempt_id: str, request: Request):
        try:
            return engine(request).get(attempt_id)
        except KeyError as exc:
            raise HTTPException(404, "Attempt not found") from exc

    @app.post("/api/experiments/{attempt_id}/reproduce", status_code=202)
    def reproduce(attempt_id: str, request: Request):
        access(request)
        try:
            return engine(request).reproduce(attempt_id)
        except KeyError as exc:
            raise HTTPException(404, "Attempt not found") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


PAGE = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Alpha Lab · Evidence Ledger</title><style>''' + ATLAS_PAGE.split('<style>')[1].split('</style>')[0] + '''
[hidden]{display:none!important}pre{white-space:pre-wrap;overflow-wrap:anywhere;max-height:500px;overflow:auto}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:15px}select{max-width:100%}
</style><header><div><small>ALPHA GRID / REPRODUCIBLE RESEARCH</small><h1>Strategy experiments & results</h1></div><a href="/">Overview</a><a href="/atlas">Market Atlas</a></header>
<p>Use a saved price dataset to test an idea. The final test period uses prices held back from training. These experiments are separate from the automatic paper worker.</p>
<label>Operational token (API-only launch)<input id="token" type="password" autocomplete="off" placeholder="Local launcher uses existing sign-in"></label>
<section><h2>Prepare data</h2><p>For a single-asset test, choose one saved dataset below. For the crypto–NSE study, load BTC and ETH hourly data in Market Atlas and an NSE daily dataset covering the same dates in 2025.</p>
<form id="equity"><label>NSE symbol<input id="symbol" value="RELIANCE.NS" required></label><label>Start<input id="eq-start" type="date" value="2025-01-01" required></label><label>End exclusive<input id="eq-end" type="date" value="2026-01-01" required></label><button>Queue equity snapshot</button></form><p id="data-status"></p><button id="refresh">Refresh datasets and jobs</button><div id="jobs"></div></section>
<section><h2>Define experiment</h2><form id="experiment"><div class="grid">
<label>Method<select id="kind"><option value="buy_hold">Buy and hold</option><option value="trend">Trend following</option><option value="volatility">Volatility sizing</option><option value="cross_market">Crypto–NSE opening-gap study</option></select></label>
<label>Hypothesis<input id="hypothesis" placeholder="What do you expect to observe?" required minlength="5"></label>
<label>Asset / NSE dataset<select id="asset"></select></label><label class="cross-only">BTC dataset (cross-market)<select id="btc"></select></label><label class="cross-only">ETH dataset (cross-market)<select id="eth"></select></label>
<label>Start UTC<input id="start" type="date" value="2025-01-01" required></label><label>Training ends<input id="train" type="date" value="2025-07-01" required></label><label>Validation ends / holdout starts<input id="validation" type="date" value="2025-10-01" required></label><label>End exclusive<input id="end" type="date" value="2026-01-01" required></label>
<label>Fee per trade (1 bp = 0.01%)<input id="fee" type="number" min="0" max="100" value="3"></label><label>Slippage (bps)<input id="slip" type="number" min="0" max="100" value="8"></label><label>Lookback bars<input id="lookback" type="number" min="5" max="120" value="20"></label><label class="cross-only">Event training quantile<input id="quantile" type="number" min="0.5" max="0.95" step="0.05" value="0.8"></label>
</div><button>Run historical test</button></form><p id="status" role="status"></p></section>
<section><h2>Saved results</h2><button id="reload">Refresh attempts</button><div id="attempts"></div><div class="controls"><label>First run<select id="left"></select></label><label>Second run<select id="right"></select></label><button id="compare">Compare</button></div><p id="result-title" role="status"></p><p id="result-summary"></p><svg id="chart" viewBox="0 0 1000 220" aria-label="Stored experiment observations"></svg><details><summary>Technical record (JSON)</summary><pre id="result"></pre></details></section>
<script>
const el=id=>document.getElementById(id);
async function api(path,body){const headers={};if(el('token').value)headers.Authorization='Bearer '+el('token').value;if(body!==undefined)headers['Content-Type']='application/json';const r=await fetch(path,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(15000)});const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail));return data;}
let datasets=[];
function populateDatasets(){
  const cross=el('kind').value==='cross_market';
  for(const role of ['asset','btc','eth']){
    const node=el(role),old=node.value;
    const matches=datasets.filter(r=>role==='asset'?
      (!cross||(r.instrument.asset_class==='equity'&&r.specification.interval==='1d')):
      r.specification.interval==='1h'&&r.instrument.instrument_id==='BINANCE:SPOT:'+role.toUpperCase()+'/USDT');
    node.replaceChildren(...matches.map(r=>new Option(r.instrument.instrument_id+' · '+r.specification.interval+' · '+r.bar_count+' bars',r.fingerprint)));
    if(matches.some(r=>r.fingerprint===old))node.value=old;
  }
  const ready=el('asset').value&&(!cross||(el('btc').value&&el('eth').value));
  el('experiment').querySelector('button').disabled=!ready;
  el('data-status').textContent=ready?datasets.length+' saved datasets':cross?'Load daily NSE prices and hourly BTC and ETH prices to run this study.':'Load a dataset in Market Atlas or save NSE prices above to begin.';
}
async function data(){try{datasets=await api('/api/atlas/datasets');populateDatasets();const jobs=await api('/api/jobs');el('jobs').replaceChildren(...jobs.jobs.slice(0,10).map(j=>{const p=document.createElement('p');p.textContent=`${j.purpose} · ${j.status} · ${j.failure_reason||j.result_reference||''}`;return p;}));}catch(e){el('data-status').textContent=e.message;}}
function show(record){el('result-title').textContent=record.attempt_id?`${record.status} · ${record.result?.conclusion||record.failure_reason||''}`:'Comparison';const result=record.result, metrics=result?.partitions?.test?.metrics;
const pct=n=>(100*n).toFixed(2)+'%';
const summary=[];
if(metrics)summary.push('Final test return '+pct(metrics.total_return),'Largest decline '+pct(metrics.max_drawdown),metrics.observations+' measured intervals');
if(result?.validation)summary.push('Review outcome: '+result.validation.replaceAll('_',' '));
if(result?.rejection_reasons?.length)summary.push(...result.rejection_reasons);
if(record.left&&record.right)summary.push(record.same_data_and_windows?'Both runs used the same data and dates.':'The runs used different data or dates.',record.warning);
el('result-summary').textContent=summary.join(' · ')||record.failure_reason||'Select a completed run to see its outcome.';
el('result').textContent=JSON.stringify(record,null,2);el('chart').replaceChildren();const values=record.result?.rows?.map(r=>r.absolute_gap)||record.result?.partitions?.test?.equity_curve?.map(r=>r.equity)||[];if(values.length>1){const lo=Math.min(...values),hi=Math.max(...values),p=document.createElementNS('http://www.w3.org/2000/svg','polyline');p.setAttribute('points',values.map((v,i)=>`${i*1000/(values.length-1)},${200-(v-lo)/(hi-lo||1)*180}`).join(' '));p.setAttribute('fill','none');p.setAttribute('stroke','#7cd6c2');p.setAttribute('stroke-width','2');el('chart').append(p);}}
async function attempts(){try{const rows=await api('/api/experiments');el('attempts').replaceChildren(...rows.map(r=>{const p=document.createElement('p');p.textContent=`${r.specification.kind} · ${r.status} · ${Math.round(r.progress*100)}% · ${r.attempt_id.slice(0,8)} `;for(const action of ['Inspect','Reproduce','Cancel']){const b=document.createElement('button');b.textContent=action;b.onclick=async()=>{b.disabled=true;try{if(action==='Inspect')show(await api('/api/experiments/'+r.attempt_id));if(action==='Reproduce'){show(await api('/api/experiments/'+r.attempt_id+'/reproduce',{}));await attempts();}if(action==='Cancel'){await api('/api/jobs/'+r.attempt_id+'/cancel',{});await attempts();}}catch(e){el('result').textContent=e.message;}finally{b.disabled=false;}};p.append(b);}return p;}));for(const id of ['left','right'])el(id).replaceChildren(...rows.map(r=>new Option(r.specification.kind+' · '+r.attempt_id.slice(0,8),r.attempt_id)));}catch(e){el('attempts').textContent='Ledger unavailable: '+e.message;}}
el('equity').onsubmit=async e=>{e.preventDefault();const b=e.target.querySelector('button');b.disabled=true;try{const job=await api('/api/atlas/equity',{symbol:el('symbol').value,start:el('eq-start').value,end:el('eq-end').value});el('data-status').textContent='Queued '+job.job_id;}catch(e){el('data-status').textContent=e.message;}finally{b.disabled=false;}};
el('experiment').onsubmit=async e=>{e.preventDefault();const b=e.target.querySelector('button');b.disabled=true;try{const cross=el('kind').value==='cross_market';const r=await api('/api/experiments',{kind:el('kind').value,hypothesis:el('hypothesis').value,datasets:cross?{equity:el('asset').value,btc:el('btc').value,eth:el('eth').value}:{asset:el('asset').value},start:el('start').value+'T00:00:00Z',train_end:el('train').value+'T00:00:00Z',validation_end:el('validation').value+'T00:00:00Z',end:el('end').value+'T00:00:00Z',fee_bps:+el('fee').value,slippage_bps:+el('slip').value,lookback:+el('lookback').value,event_quantile:+el('quantile').value});el('status').textContent='Attempt '+r.attempt_id+' · '+r.status;await attempts();}catch(e){el('status').textContent=e.message;}finally{b.disabled=false;}};
const ideas={buy_hold:'Holding the asset earns a positive return after costs.',trend:'Following the trend improves on buy and hold after costs.',volatility:'Sizing positions by volatility reduces the largest decline.',cross_market:'Overnight crypto volatility is associated with later NSE opening gaps.'};
let suggested='';
function chooseMethod(){const kind=el('kind').value, field=el('hypothesis');if(!field.value||field.value===suggested)field.value=ideas[kind];suggested=ideas[kind];document.querySelectorAll('.cross-only').forEach(label=>label.hidden=kind!=='cross_market');populateDatasets();}
el('kind').onchange=chooseMethod;chooseMethod();
el('refresh').onclick=data;el('reload').onclick=attempts;el('compare').onclick=async()=>{try{show(await api('/api/experiments/compare?'+new URLSearchParams({left:el('left').value,right:el('right').value})));}catch(e){el('result').textContent=e.message;}};data();attempts();
</script></html>'''
