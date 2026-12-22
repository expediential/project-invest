"""Plain-language overview backed by the existing portfolio, decisions and ledger APIs."""
from html import escape


def render_home(app_name: str, auto_local_auth: bool = False, remote_auth: bool = False, viewer: bool = False,
                intelligence: bool = False) -> str:
    auth = '<span class="pill">Local controls connected</span>' if auto_local_auth else '<label>Operational token<input id="token" type="password" autocomplete="off"></label>'
    if remote_auth:
        auth = '<span class="pill">Remote session connected</span><button id="logout">Sign out</button>'
    if viewer:
        auth = '<span class="pill">Read-only phone view</span>'
    link = '<a href="/intelligence">Research Intelligence</a>' if intelligence and not viewer else ""
    return (PAGE.replace("</nav>", link + "</nav>", 1).replace("__TITLE__", escape(app_name)).replace("__AUTH__", auth)
            .replace("__VIEW__", "viewer" if viewer else "host")
            .replace("__MARKETS__", "#market-prices" if viewer else "/atlas")
            .replace("__RESEARCH__", "#research-results" if viewer else "/research")
            .replace("__TERMINAL__", "#latest-decisions" if viewer else "/terminal")
            .replace("__DETAILS__", "#latest-decisions" if viewer else "/terminal#orders"))


PAGE = r'''<!doctype html><html lang="en" data-view="__VIEW__"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__ · Overview</title><style>
html[data-view="viewer"] .host-only{display:none!important}:root{color-scheme:dark;--bg:#101014;--card:#202025;--border:#3a3942;--text:#f4f3f7;--muted:#aaa7b5;--lime:#ddff8c;--purple:#b59cff}*{box-sizing:border-box}body{margin:0;color:var(--text);font-family:Inter,'Segoe UI',sans-serif;background:radial-gradient(ellipse at 0 90%,#38214e 0,transparent 45%),radial-gradient(ellipse at 100% 0,#49322a 0,transparent 45%),#09090d;min-height:100vh;padding:32px}
.shell{max-width:1390px;margin:auto;border:1px solid #57515f;border-radius:24px;overflow:hidden;background:linear-gradient(140deg,#201820,#101014 30%);box-shadow:0 22px 80px #0007}header{display:flex;align-items:center;justify-content:space-between;gap:20px;padding:25px 30px;border-bottom:1px solid var(--border)}.brand{font-size:21px;font-weight:750;letter-spacing:-.7px}.brand span{color:var(--lime)}nav{display:flex;gap:8px;flex-wrap:wrap}a{color:var(--text);text-decoration:none}nav a{padding:10px 14px;border-radius:30px;font-size:13px;color:var(--muted)}nav a:hover,nav .active{background:#34303d;color:white}main{padding:28px 30px}.intro{display:flex;align-items:center;justify-content:space-between;gap:20px;margin-bottom:25px}h1{font-size:29px;letter-spacing:-1px;margin:0 0 8px}h2{font-size:16px;margin:0 0 16px}h3{font-size:14px;margin:0 0 8px}p{color:var(--muted);font-size:13px;line-height:1.6;margin:6px 0}.pill{display:inline-block;border:1px solid #4b4854;border-radius:20px;padding:6px 10px;font-size:11px;color:var(--lime)}button,.link-button{border:1px solid #57515f;background:#2b2732;color:white;border-radius:12px;padding:11px 15px;font:inherit;font-size:12px;cursor:pointer}button:hover,.link-button:hover{border-color:var(--purple)}button:disabled{opacity:.55;cursor:wait}.primary{background:var(--lime);color:#192011;border-color:var(--lime);font-weight:700}.grid{display:grid;grid-template-columns:minmax(0,2.25fr) minmax(260px,1fr);gap:20px}.metrics{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-bottom:20px}.card{padding:22px;border:1px solid var(--border);border-radius:18px;background:linear-gradient(130deg,#2a252e,#1d1d22)}.metric .label{font-size:12px;color:var(--muted)}.metric strong{display:block;font-size:25px;font-variant-numeric:tabular-nums;letter-spacing:-.7px;margin:14px 0}.metric small{font-size:11px;color:var(--muted)}.callout{background:linear-gradient(120deg,#f3a6cf,#e6f4a7 58%,#ab8df3);color:#1b1423}.callout p{color:#332c3b}.callout .link-button{display:inline-block;background:#242029;color:white;margin-top:12px}.aside{display:grid;gap:18px;align-content:start}.card-head{display:flex;justify-content:space-between;align-items:center;gap:12px}.chart{height:200px;width:100%;display:block}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:12px}th{text-align:left;color:var(--muted);font-weight:500}td,th{padding:15px 9px;border-bottom:1px solid #ffffff10;vertical-align:top}td:last-child{max-width:380px;line-height:1.5;color:#bbb7c8}.tag{font-size:10px;border-radius:7px;padding:5px 8px;background:#343139;display:inline-block}.BUY,.FILLED{color:var(--lime)}.SELL{color:#ffadcc}.HOLD,.SKIPPED{color:#c9c3d9}.REJECTED{color:#ffb29c}.row{display:flex;justify-content:space-between;gap:12px;padding:11px 0;border-bottom:1px solid #ffffff10;font-size:12px}.row span{color:var(--muted)}.actions{display:flex;gap:9px;flex-wrap:wrap;margin-top:15px}.bottom{margin-top:20px}.error{color:#ffbfab}.empty{padding:20px 0;color:var(--muted);font-size:13px}.status{font-size:12px;color:var(--muted);white-space:pre-wrap}label{font-size:11px;color:var(--muted)}input{display:block;background:#201c27;border:1px solid #585260;border-radius:6px;padding:8px;color:white;width:180px}footer{padding:18px 30px;border-top:1px solid var(--border);display:flex;gap:15px;justify-content:space-between;color:var(--muted);font-size:11px}.progress{height:5px;background:#393440;border-radius:8px;overflow:hidden;margin:8px 0}.progress div{background:var(--purple);height:100%}
@media(max-width:1000px){body{padding:14px}.grid{grid-template-columns:1fr}.aside{grid-template-columns:1fr 1fr}header,.intro{align-items:flex-start;flex-direction:column}}@media(max-width:600px){main,header{padding:20px}.metrics,.aside{grid-template-columns:1fr}.metric strong{margin:9px 0}.intro .actions{margin-top:0}nav a{padding:8px}footer{flex-direction:column}}
.catalog-fields{display:grid;gap:10px;margin:12px 0}.catalog-fields label{display:grid;gap:4px;font-size:13px;color:var(--muted)}.catalog-fields select{width:100%;min-width:0;min-height:40px}.catalog-fields+div{overflow-wrap:anywhere}
.grid>*,.aside>*,.card{min-width:0}.card-head{flex-wrap:wrap}.row>*{min-width:0;overflow-wrap:anywhere}
.tape-head{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:20px 0 6px}.tape-head select{background:#211d29;color:var(--text);padding:7px;border:1px solid var(--border);border-radius:6px}.tape-head strong{font:600 14px monospace}#tape{width:100%;display:block;background:#18171c;border-radius:8px}#tape text{fill:#bcb8c5;font:12px monospace}.family-bar{display:inline-block;height:5px;border-radius:4px;vertical-align:middle;margin-right:8px}.risk-stats{display:flex;gap:2rem;flex-wrap:wrap;margin:12px 0}.risk-stats span,.scrub{font-size:12px;color:var(--muted)}.risk-stats strong{display:block;color:var(--text);font-size:19px;font-variant-numeric:tabular-nums}.risk-stats span:last-child strong{color:#ffb29c}#chart{display:block;width:100%;background:#17161b;border-radius:8px}#chart text{fill:#ccc6d4;font:12px monospace}.scrub{display:flex;align-items:center;gap:12px;margin-top:10px}.scrub input{width:55%;accent-color:var(--purple)}#risk-readout{display:block;font-size:12px;margin:5px 0}.card select{background:#211d29;color:var(--text);border:1px solid var(--border);border-radius:6px;padding:6px}.tape-head{flex-wrap:wrap}
#target-form{border-top:1px solid var(--border);padding-top:16px;margin-top:14px}
#target-form [hidden]{display:none}
#target-form input{min-width:0;background:#211d29;color:var(--text);color-scheme:dark;border:1px solid var(--border);padding:7px;border-radius:6px}
#target-form label{min-width:0;font-size:13px;color:var(--muted)}
#target-form h3{margin:0 0 6px}
#auto-prices{margin:14px 0 24px;display:grid;gap:8px;grid-template-columns:repeat(auto-fit,minmax(min(165px,100%),1fr))}
#auto-prices article{background:#18171c;padding:12px;border-radius:10px;min-width:0;font-size:13px;font-variant-numeric:tabular-nums}
#auto-prices article p{margin:5px 0;font-size:12px}
#auto-prices summary{margin-top:9px;cursor:pointer;color:var(--muted)}
#target-form .tape-head{margin:12px 0;align-items:flex-end;justify-content:flex-start}
#target-form input,#target-form select{height:38px;font-size:16px;display:block;margin-top:4px;max-width:100%}
#target-out{font-size:13px;line-height:1.5;overflow-wrap:anywhere}
#target-out summary{color:var(--muted);cursor:pointer;padding:9px 0}
.target-split{display:flex;justify-content:space-between;gap:12px;margin:12px 0 6px;font-variant-numeric:tabular-nums}
.target-split strong:first-child{color:var(--lime)}
.target-split strong:last-child{color:#ffadcc;text-align:right}
.target-bar{height:7px;border-radius:6px;background:#ffadcc;overflow:hidden;margin-bottom:10px}
.target-bar div{height:100%;background:var(--lime)}
</style><div class="shell"><header><a href="/" class="brand"><span>↗</span> __TITLE__ <span class="pill">Paper mode</span></a><nav aria-label="Main navigation"><a href="/" class="active">Overview</a><a href="__MARKETS__">Markets</a><a href="__RESEARCH__">Research & results</a><a href="__TERMINAL__">Trade details</a></nav>__AUTH__</header>
<main><div class="intro"><div><h1>Automatic paper trading</h1><p>The host checks completed candles, records simulated buys and sells, and tests strategies after positions close.</p></div><button id="refresh">Refresh overview ↻</button></div>
<div class="grid"><div><div class="metrics"><article class="card metric"><div class="label">Paper portfolio value</div><strong id="equity">—</strong><small id="portfolio-note">Reading saved portfolio…</small></article><article class="card metric"><div class="label">Total simulated profit / loss</div><strong id="pnl">—</strong><small>After recorded costs · not real money</small></article><article class="card metric"><div class="label">Cash available</div><strong id="cash">—</strong><small id="exposure">Exposure unavailable</small></article></div>
<section class="card" id="market-prices" aria-label="Updating market prices"><div class="card-head"><h2>Market prices</h2><span class="pill" id="quote-state">Connecting…</span></div><p id="quote-note">Connecting to your configured market provider…</p><div class="scroll"><table><thead><tr><th>Instrument</th><th>Latest price</th><th>Market time</th><th>Feed status</th></tr></thead><tbody id="quotes"></tbody></table></div><div class="tape-head"><label>Price history <select id="tape-symbol"></select></label><label>Show <select id="tape-window"><option value="0">All samples</option><option value="60">Last minute</option><option value="300">Last 5 minutes</option></select></label><strong id="tape-return"></strong></div><svg id="tape" role="img" aria-label="Observed market price by time" viewBox="0 0 640 156"></svg><p id="tape-caption"></p><p id="quote-updated" role="status"></p>
<form id="target-form" hidden>
<h3>Automatic · 5 minutes</h3><p>Where will each price finish? A tie counts as above. Near 50% means no clear direction. Keep the host running to learn with this page closed.</p>
<div id="auto-prices">Waiting for the first forecasts…</div>
<h3>Will it reach my price?</h3>
<div class="tape-head"><label>Check <select id="target-mode"><option value="close">At the end</option><option value="touch">Any time in the window</option></select></label>
<label>Time window <select id="target-minutes"><option value="5" selected>Next 5 minutes</option><option value="15">Next 15 minutes</option><option value="30">Next 30 minutes</option><option value="60">Next hour</option><option value="custom">From / to</option></select></label></div>
<div id="target-times" hidden><div class="tape-head"><label>From <input type="datetime-local" id="target-from"></label><label>To <input type="datetime-local" id="target-to"></label></div><p id="target-zone"></p></div>
<div class="tape-head"><label>Target price (USDT)<input type="number" id="target-price" required step="any" inputmode="decimal" placeholder="Enter price"></label>
<button class="primary" type="submit">Check target</button></div><div id="target-out" role="status" aria-live="polite"></div></form></section>
<section class="card"><div class="card-head"><h2>Portfolio history</h2><label>Measure <select id="risk-view"><option value="equity">Paper equity</option><option value="drawdown">Drawdown</option></select></label></div><div class="risk-stats"><span>Latest equity <strong id="risk-equity">—</strong></span><span>Worst observed decline <strong id="risk-loss">—</strong></span></div><svg id="chart" viewBox="0 0 640 180" role="img" aria-label="Portfolio history by observation time"></svg><label class="scrub">Inspect observation <input id="risk-point" type="range" min="0" max="0" value="0" disabled></label><output id="risk-readout" for="risk-point"></output><p id="chart-note">Loading history…</p></section>
<section class="card bottom" id="latest-decisions"><div class="card-head"><h2>Latest decisions</h2><a href="__DETAILS__">View details ↗</a></div><p>A HOLD is a decision to wait. The reason shows which check or condition prevented a trade.</p><div class="scroll"><table><thead><tr><th>Time</th><th>Instrument</th><th>Decision</th><th>Execution</th><th>Why</th></tr></thead><tbody id="decisions"></tbody></table></div><p id="decision-note"></p></section></div>
<aside class="aside"><article class="card callout"><h2>Strategy research</h2><p>Automatic research ranks strategies on historical data. A strategy still needs a current signal and risk approval to trade.</p><a class="link-button" href="__RESEARCH__">View research →</a></article>
<section class="card"><h2>Paper-trading activity</h2><span id="worker-state" class="pill">Checking worker…</span><p id="worker-note"></p><div id="activity">Reading system state…</div><p id="cadence"></p><div class="host-only"><label for="compute">Next research job uses</label><select id="compute" style="display:block;width:100%;padding:10px;margin-top:8px;border-radius:8px;background:#292531;color:white"><option value="">Use host settings</option><option value="cpu">Single CPU worker</option><option value="full-cpu">All allocated CPU cores</option><option value="cuda">CUDA GPU + allocated CPU cores</option></select><p>Uses the server's allocated resources. GPU screening still requires CPU validation.</p><div class="actions"><button id="trade" class="primary">Check again now</button><button id="research" title="Queue Research Cycle">Run extra research</button></div><p id="action-status" class="status" role="status"></p></div></section>
<section class="card"><div class="card-head"><h2>Learning from alternatives</h2><span class="pill">Forward evidence</span></div><p>We record other strategies before future prices arrive, then compare their hypothetical outcomes. This can teach us from a HOLD, too.</p><div id="evidence-counts">Reading evidence…</div><p id="evidence-note"></p><div id="evidence-learning"></div><details><summary>Latest recorded comparison</summary><div id="evidence-latest"></div></details></section>
<section class="card"><h2>Learning from completed trades</h2><div id="learning">Reading trade outcomes…</div><p id="learning-note">Open positions do not count as completed training examples.</p></section>
<section class="card" id="research-results"><h2>Which strategies can trade?</h2><div id="readiness">Reading validation evidence…</div><p id="readiness-note"></p><a href="/api/strategies/catalog" target="_blank" rel="noopener">View algorithm catalog & sources ↗</a></section>
<section class="card"><details id="catalog-panel"><summary>Strategy library &amp; research results</summary>
<p id="catalog-status" role="status"></p>
<div class="catalog-fields"><label>Research instrument<select id="catalog-symbol"></select></label>
<label>Method<select id="catalog-family"></select></label>
<label>Show variants<select id="catalog-filter"><option value="all">All variants</option><option value="passed">Passed at last check</option><option value="failed">Did not pass at last check</option><option value="checked">All previously checked</option><option value="unchecked">Awaiting first check</option></select></label>
<label>Strategy variant<select id="catalog-strategy"></select></label></div>
<div id="algorithms"></div></details></section>
<section class="card"><h2>Research queue</h2><div id="jobs">Reading jobs…</div><a href="__RESEARCH__">Inspect results & comparisons →</a></section></aside></div>
<section class="card bottom"><div class="card-head"><h2>Open paper positions</h2><a href="__MARKETS__">Explore markets ↗</a></div><div class="scroll"><table><thead><tr><th>Instrument</th><th>Quantity</th><th>Last stored price</th><th>Unrealized P&L</th></tr></thead><tbody id="positions"></tbody></table></div><p id="positions-note"></p></section>
<section class="card bottom"><h2>Paper trade receipts</h2><p id="receipts-note">Reading the paper ledger…</p><div class="scroll"><table><thead><tr><th>Filled at</th><th>Instrument</th><th>Side</th><th>Quantity</th><th>Reference price</th><th>Simulated fill</th><th>Fee</th><th>Price source</th><th>Candle opened</th></tr></thead><tbody id="receipts"></tbody></table></div></section>
<section class="card bottom"><div class="card-head"><h2>Watch-only wallets</h2><button id="wallet-refresh">Refresh balances</button></div>
<p>Bitcoin mainnet confirmed balances and Ethereum finalized native ETH. Balances stay separate from your paper account.</p>
<form id="wallet-form" class="actions host-only"><label>Network<select id="wallet-net"><option>BTC</option><option>ETH</option></select></label>
<label>Public receiving address<input id="wallet-address" required maxlength="90" autocomplete="off" spellcheck="false"></label>
<label>Label (optional)<input id="wallet-label" maxlength="40"></label><button>Watch address</button></form>
<p class="host-only">Adding an address lets the host query public blockchain services and display the balance to signed-in viewers. Enter only a public receiving address.</p>
<p id="wallet-note" role="status"></p><div id="wallet-list"></div></section>
</main><footer><span id="updated">Waiting for first refresh</span><span>Historical data and simulated trading · compute runs on the server</span></footer></div>
<script>
const el=id=>document.getElementById(id);let loading=false;let currency='INR';let actionBusy=false;
const num=x=>typeof x==='number'&&Number.isFinite(x)?x.toLocaleString(undefined,{maximumFractionDigits:2}):'Unavailable';
const money=x=>typeof x==='number'&&Number.isFinite(x)?currency+' '+num(x):'Unavailable';
const quantity=x=>typeof x==='number'&&Number.isFinite(x)?x.toLocaleString(undefined,{maximumFractionDigits:8}):'Unavailable';
const stamp=x=>x?new Date(x).toLocaleString():'Not recorded';
async function api(path,body,timeout=15000){const headers={};const token=el('token')?.value.trim();if(token)headers.Authorization='Bearer '+token;if(body!==undefined)headers['Content-Type']='application/json';const r=await fetch(path,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(timeout)});const data=await r.json();if(!r.ok)throw Error(typeof data.detail==='string'?data.detail:JSON.stringify(data.detail));return data;}
function row(label,value){const d=document.createElement('div');d.className='row';const a=document.createElement('span'),b=document.createElement('strong');a.textContent=label;b.textContent=value;d.append(a,b);return d;}
function cells(values){const tr=document.createElement('tr');for(const v of values){const td=document.createElement('td');if(v instanceof Node)td.append(v);else td.textContent=v;tr.append(td);}return tr;}
function tag(text){const span=document.createElement('span');span.className='tag '+(/^[A-Z_]+$/.test(text||'')?text:'');span.textContent=text||'Unavailable';return span;}
function researchActivity(worker){
  const reasons={startup:'Host started',scheduled:'Scheduled check',completed_trade:'A paper position closed',
    new_validation_window:'New candle after the previous search found no validated entry',retry:'Retry after an error'};
  const rows=[row('Research worker',worker?.state||'not reported')];
  if(worker?.cycle_reason)rows.push(row('Last research trigger',reasons[worker.cycle_reason]||worker.cycle_reason));
  if(worker?.next_cycle_at && ['idle','failed'].includes(worker.state))rows.push(row('Next research check',stamp(worker.next_cycle_at)));
  return rows;
}
function workerStatus(data){
  const worker=data.worker||{}, state=worker.state||'not_reported';
  const labels={running:'Checking markets',idle:'Waiting for next scheduled check',starting:'Starting worker',stopped:'Automatic checks stopped',stale:'Worker heartbeat is stale',failed:'Last worker check failed',not_reported:'Worker has not connected'};
  el('worker-state').textContent=labels[state]||state;
  let note='Completed checks record portfolio history even when there is no trade.';
  if(['stopped','stale','not_reported'].includes(state)){
    note=data.automatic_recovery?'The launcher is connected and supervises worker recovery.':'Start the launcher for this account to connect the automatic workers.';
  }else if(state==='running'){
    note='A paper check is in progress. Overlapping checks are rejected.';
  }
  el('worker-note').textContent=data.worker_status_error?'Worker status unavailable: '+data.worker_status_error:worker.last_error||note;
}
async function panel(path,render,errorNode){try{render(await api(path));el(errorNode).classList.remove('error');return true;}catch(e){el(errorNode).textContent='Unavailable: '+e.message+' (previous values may be stale)';el(errorNode).classList.add('error');return false;}}
async function refresh(){if(loading)return;loading=true;el('refresh').disabled=true;try{const results=await Promise.allSettled([
panel('/api/trades?limit=10',orders=>{
  const fills=orders.filter(o=>o.status==='FILLED').reverse();
  el('receipts').replaceChildren(...fills.map(o=>cells([stamp(o.timestamp),o.symbol,o.action,quantity(o.quantity),
    quantity(o.requested_price),quantity(o.fill_price),quantity(o.fee_paid),
    [o.candle_source,o.candle_interval,o.candle_witness && ('Checked against '+o.candle_witness.observations.length+' × '+o.candle_witness.child_interval)].filter(Boolean).join(' · ')||'Not recorded',stamp(o.candle_at)])));
  el('receipts-note').textContent=fills.length?'Automatic paper fills use the completed candle close as their reference price. The simulated fill includes modeled slippage.':'No fills in the latest ledger entries.';
},'receipts-note'),
panel('/api/portfolio/summary',p=>{currency=p.base_currency||'INR';el('equity').textContent=money(p.equity);el('pnl').textContent=money(p.total_pnl);el('cash').textContent=money(p.cash);el('portfolio-note').textContent=p.state==='empty'?'No simulated trades recorded yet.':'Marked '+stamp(p.as_of);el('exposure').textContent='Invested: '+num(p.gross_exposure_pct)+'%';el('positions').replaceChildren(...(p.positions||[]).map(x=>cells([x.symbol,quantity(x.quantity),money(x.last_price),money(x.unrealized_pnl)])));el('positions-note').textContent=(p.positions||[]).length?'Values use the last stored market observations.':'No open paper positions.';},'portfolio-note'),
panel('/api/portfolio/chart',updateRisk,'chart-note'),
panel('/api/events?limit=12',events=>{el('decisions').replaceChildren(...events.slice().reverse().map(e=>cells([stamp(e.timestamp),e.symbol,tag(e.signal_action),tag(e.order_status),e.order_note||e.signal_reason||'No explanation recorded'])));el('decision-note').textContent=events.length?'Most recent recorded decisions, including blocked and skipped orders.':'No decisions recorded yet. Waiting for the first paper check.';},'decision-note'),
panel('/api/trading/insights',data=>{workerStatus(data);el('learning').replaceChildren(row('Completed trades',num(data.closed_trades)),row('Observed win rate',data.win_rate===null?'Not enough data':num(data.win_rate*100)+'%'),row('Learning scope','Closed paper outcomes'));el('learning-note').textContent=data.learning_note;el('activity').replaceChildren(row('Automatic recovery',data.automatic_recovery?'Launcher connected':'Launcher not connected'),row('Next paper check',stamp(data.worker?.next_cycle_at)),row('Worker restarts',num(data.worker?.restart_count||0)),...researchActivity(data.research_worker),row('Last completed check',stamp(data.last_cycle_at)),row('Last cycle duration',data.last_cycle_seconds===null?'Not recorded':num(data.last_cycle_seconds)+' s'),row('Symbols checked',num(data.symbols_checked)),...Object.entries(data.symbol_data_errors||{}).map(([symbol,reason])=>row(symbol+' · data unavailable',reason)));el('cadence').textContent='Automatic worker checks every '+num(data.interval_seconds/60)+' minutes when running. Entry requires a validated strategy and risk approval.';},'learning'),
panel('/api/strategies/readiness',data=>{el('readiness').replaceChildren(...data.symbols.map(item=>{const block=document.createElement('div');block.append(row(item.symbol,item.eligible+' passed out of '+item.candidates+' retained candidates'));const note=document.createElement('p');note.textContent=item.reason+' Best validation trade count: '+item.validation_trades+'; minimum: '+data.required_validation_trades+'.';block.append(note);
const exits=item.exit_summary;
if(exits?.tested){
  const info=document.createElement('p');
  const measured=exits.tested-exits.unknown;
  info.textContent=measured?exits.profitable_on_both+' of '+measured+' holdouts were profitable both with and without the test-end sale.':'';
  if(exits.cutoff_dependent)info.textContent+=' Only the test-end sale made '+exits.cutoff_dependent+' profitable.';
  if(exits.largest_win_dependent)info.textContent+=' '+exits.largest_win_dependent+' relied on the largest win.';
  if(measured && exits.profitable_without_best!=null)info.textContent+=' '+exits.profitable_without_best+' stayed profitable without that win and the test-end sale.';
  if(exits.unknown)info.textContent+=' Exit breakdown pending for '+exits.unknown+'.';
  block.append(info);
}
const trials=item.regime_trials||[];
if(trials.length){
  const detail=document.createElement('details'), title=document.createElement('summary');
  detail.dataset.pair=item.symbol;
  detail.open=Array.from(el('readiness').querySelectorAll('details[open]')).some(d=>d.dataset.pair===item.symbol);
  title.textContent='After a drop or in a range · '+trials.filter(t=>t.eligible).length+' of '+trials.length+' eligible';
  detail.append(title);
  const pct=x=>(x*100).toFixed(2)+'%';
  for(const t of trials){
    const context=t.condition==='after_decline'?'Down over 4% in 72h':'Within ±2% over 24h';
    const name=t.family==='sma_cross'?'MA crossover':t.midpoint_exit?'Donchian · midpoint exit':'Donchian · channel low exit';
    detail.append(row(context,name));
    const result=document.createElement('p');
    const sample=t.rule_exit_return!=null?'Validation without cutoff sales '+pct(t.rule_exit_return)+' across '+t.rule_exit_trades+' strategy exits':t.validation_return===null?'Validation unavailable':'Validation '+pct(t.validation_return)+' across '+t.validation_trades+' simulated trades';
    const recent=t.holdout_return===null?'Holdout unavailable':'Holdout '+pct(t.holdout_return);
    result.textContent=sample+' · '+recent+'. '+t.reason;
    detail.append(result);
  }
  block.append(detail);
}
const finalists=item.family_finalists||[];
if(finalists.length){
  const detail=document.createElement('details'), title=document.createElement('summary');
  title.textContent='Algorithm comparison · walk-forward validation';detail.append(title);
  const scale=Math.max(...finalists.map(f=>Math.abs(f.validation_return)),0.000001);
  for(const f of finalists){
    const entry=row(f.family.replaceAll('_',' '),(f.validation_return*100).toFixed(2)+'% · '+f.validation_trades+' trades');
    const bar=document.createElement('i');bar.className='family-bar';bar.style.width=(54*Math.abs(f.validation_return)/scale)+'px';
    bar.style.background=f.validation_return>=0?'var(--lime)':'#ffadcc';entry.lastChild.prepend(bar);detail.append(entry);
  }
  block.append(detail);
}return block;}));el('readiness-note').textContent=data.next_step;},'readiness-note'),
panel('/api/research/decision-evidence',data=>{el('evidence-counts').replaceChildren(row('Waiting for future candles',num(data.counts.pending||0)),row('Completed comparisons',num(data.counts.resolved||0)),row('Excluded data windows',num(data.counts.excluded||0)));el('evidence-note').textContent=data.error||(!data.enabled?'Alternative evidence is disabled.':data.learning_enabled?'Only mature evidence can make a small ranking adjustment. Trading gates still apply.':'Observation only: ranking adjustments are disabled.');el('evidence-learning').replaceChildren(...(data.learning||[]).flatMap(c=>c.families.map(f=>
  row([c.symbol,c.regime,f.family.replaceAll('_',' ')].join(' / '),
    f.state==='warming_up'?f.active_samples+' of '+c.minimum_active_samples+' active samples needed':
    f.active_samples+' active samples / '+(f.adjustment===0?'no adjustment':f.adjustment.toFixed(4)+' ranking points')))));
const recent=data.episodes?.[0];el('evidence-latest').replaceChildren();if(recent){el('evidence-latest').append(row(recent.decision.symbol,recent.state),row('Recorded before outcomes',stamp(recent.decision.created_at)),row('Data source',recent.decision.source),row('Actual decision signal',recent.decision.selected.action),row('Decision fingerprint',recent.decision_hash.slice(0,16)));const replay=document.createElement('a');replay.textContent='Verify this decision by replay ↗';replay.href='/api/research/decision-evidence/'+recent.id+'/replay';replay.target='_blank';replay.rel='noopener';if(document.documentElement.dataset.view!=='viewer')el('evidence-latest').append(replay);if(recent.outcome?.candidates){el('evidence-latest').append(row('Chosen posture (hypothetical)',num(recent.outcome.selected_return*100)+'%'));for(const c of recent.outcome.candidates)el('evidence-latest').append(row(c.family+' · '+c.action,num(c.net_return*100)+'% hypothetical'));}else el('evidence-latest').append(row('Outcome',recent.outcome?.reason||'Waiting; results are not invented.'));}else el('evidence-latest').textContent='Starts automatically with the next fresh paper check.';},'evidence-note'),
panel('/api/jobs?limit=4',data=>{el('jobs').replaceChildren(...data.jobs.map(j=>row(j.purpose,j.status)));if(!data.jobs.length)el('jobs').textContent='No extra jobs queued. Scheduled research runs separately.';},'jobs')]);const failed=results.filter(r=>r.status!=='fulfilled'||!r.value).length;el('updated').textContent=(failed?failed+' sections unavailable · refresh attempted: ':'Last successful overview refresh: ')+new Date().toLocaleTimeString();}finally{loading=false;el('refresh').disabled=false;}}
async function action(kind){if(actionBusy)return;actionBusy=true;el('trade').disabled=true;el('research').disabled=true;el('action-status').textContent=kind==='trade'?'Checking available paper-trading decisions…':'Queueing research…';try{const data=await api(kind==='trade'?'/api/trading/run':'/api/jobs/research',kind==='trade'?{}:{compute_mode:el('compute').value||null},kind==='trade'?120000:15000);el('action-status').textContent=kind==='trade'?`Finished: ${data.results?.length||0} instruments checked. Read the reasons under Latest decisions.`:'Research queued. Track it in Research queue.';await refresh();}catch(e){el('action-status').textContent='Request did not complete: '+e.message+'. Refresh status before retrying; the server may still be working.';}finally{actionBusy=false;el('trade').disabled=false;el('research').disabled=false;}}
if(el('logout'))el('logout').onclick=async()=>{await fetch('/api/session',{method:'DELETE'});location.href='/login';};
function svgMark(parent,name,attrs,text=''){
  const n=document.createElementNS('http://www.w3.org/2000/svg',name);
  for(const [key,value] of Object.entries(attrs))n.setAttribute(key,value);
  n.textContent=text;parent.append(n);return n;
}
let riskData=null;
function updateRisk(data){
  const slider=el('risk-point'), prior=riskData?.points[Number(slider.value)];
  const followLatest=!riskData||Number(slider.value)===riskData.points.length-1;
  riskData=data;slider.max=Math.max(0,data.points.length-1);slider.disabled=data.points.length<2;
  const saved=data.points.findIndex(p=>p.snapshot_id===prior?.snapshot_id);
  slider.value=followLatest||saved<0?slider.max:saved;
  el('chart-note').textContent=data.observed_count?data.points.length+' plotted from '+data.observed_count+' saved observations. Declines are measured from the highest equity in this window.':'Waiting for the first saved paper portfolio observation.';
  drawRisk();
}
function drawRisk(){
  if(!riskData)return;
  const {points,currency:unit,max_drawdown_pct:worst}=riskData;
  const svg=el('chart'), drawdown=el('risk-view').value==='drawdown';
  const add=(name,attrs,text)=>svgMark(svg,name,attrs,text);
  const format=v=>drawdown?num(v)+'%':unit+' '+num(v);
  const val=p=>drawdown?(p.drawdown_pct===null?null:-p.drawdown_pct):p.equity;
  svg.replaceChildren();el('risk-readout').textContent='';
  el('risk-equity').textContent=points.length?unit+' '+num(points.at(-1).equity):'—';
  el('risk-loss').textContent=worst===null?'—':num(worst)+'%';
  if(!points.length)return;
  const picked=points[Number(el('risk-point').value)], v=val(picked);
  el('risk-readout').textContent=stamp(picked.captured_at)+' · '+(v===null?'No positive equity peak yet':format(v));
  const values=points.map(val).filter(v=>v!==null);
  if(!values.length)return;
  const first=Date.parse(points[0].captured_at), last=Date.parse(points.at(-1).captured_at);
  const low=Math.min(...values), high=drawdown?0:Math.max(...values);
  const x=p=>last===first?268:14+508*(Date.parse(p.captured_at)-first)/(last-first);
  const y=v=>low===high?80:144-125*(v-low)/(high-low);
  for(const v of new Set([low,high])){
    add('line',{x1:14,x2:524,y1:y(v),y2:y(v),stroke:'#453e50'});
    add('text',{x:531,y:y(v)+4},drawdown?num(v)+'%':num(v));
  }
  const color=drawdown?'#ffb29c':'#ddff8c';
  let path='',previous=null;
  for(const p of points){
    const v=val(p);if(v===null){previous=null;continue;}
    const start=previous!==p.segment;
    path+=(start?'M':'L')+x(p)+' '+y(v)+' ';
    if(start)add('circle',{cx:x(p),cy:y(v),r:2.5,fill:color});
    previous=p.segment;
  }
  add('path',{d:path,stroke:color,'stroke-width':2,fill:'none'});
  const trough=points.find(p=>p.snapshot_id===riskData.trough_id);
  if(trough)add('circle',{cx:x(trough),cy:y(val(trough)),r:5,fill:'none',stroke:'#ffb29c'});
  for(const [t,anchor,pos] of [[first,'start',14],[last,'end',522]]){
    const date=new Date(t);add('text',{x:pos,y:168,'text-anchor':anchor},date.toLocaleDateString()+' '+date.toLocaleTimeString());
  }
  add('line',{x1:x(picked),x2:x(picked),y1:12,y2:146,stroke:'#ada0c4','stroke-dasharray':'3 4'});
  if(v!==null)add('circle',{cx:x(picked),cy:y(v),r:4,fill:'#b59cff'});
}
el('risk-point').oninput=drawRisk;el('risk-view').onchange=drawRisk;
let quoteRows=[], gapSeconds=30, snapshotTime=0, snapshotReceived=0, feedDisconnected=false;
function drawTape(){
  const q=quoteRows.find(x=>x.symbol===el('tape-symbol').value);
  const history=q?.history||[], seconds=Number(el('tape-window').value);
  const now=snapshotTime+(performance.now()-snapshotReceived);
  const cutoff=now-seconds*1000;
  const points=seconds?history.filter(([t])=>t>=cutoff&&t<=now):history, svg=el('tape');
  svg.replaceChildren();
  const add=(name,attrs,text)=>svgMark(svg,name,attrs,text);
  el('tape-return').textContent='';
  const state=feedDisconnected?'Feed disconnected':q?.state;
  if(!points.length){
    el('tape-caption').textContent=q?q.symbol+' · '+state+' · '+(seconds?'No observations in this time window.':'Waiting for a provider observation.'):'Waiting for a market instrument.';
    return;
  }
  const [start,first]=points[0],[end,last]=points.at(-1);
  const prices=points.map(p=>p[1]), low=Math.min(...prices), high=Math.max(...prices);
  const left=seconds?cutoff:start, right=seconds?now:end;
  const x=t=>right===left?265:12+(t-left)*506/(right-left);
  const y=p=>high===low?69:120-106*(p-low)/(high-low);
  const color=last>=first?'#ddff8c':'#ffadcc';
  const change=(last/first-1)*100;
  if(points.length>1)el('tape-return').textContent=(change>0?'+':'')+change.toFixed(3)+'% in view';
  for(const p of new Set([low,high])){
    add('line',{x1:12,x2:520,y1:y(p),y2:y(p),stroke:'#403b48'});
    add('text',{x:528,y:y(p)+4},quantity(p));
  }
  let path='';
  points.forEach(([t,p],i)=>{
    const gap=i===0||t-points[i-1][0]>gapSeconds*1000;
    path+=(gap?'M':'L')+x(t)+' '+y(p)+' ';
    if(gap)add('circle',{cx:x(t),cy:y(p),r:2,fill:color});
  });
  add('path',{d:path,stroke:color,'stroke-width':2,fill:'none'});
  add('circle',{cx:x(end),cy:y(last),r:3,fill:color});
  for(const [t,anchor] of (left===right?[[left,'middle']]:[[left,'start'],[right,'end']]))
    add('text',{x:x(t),y:146,'text-anchor':anchor},new Date(t).toLocaleTimeString());
  el('tape-caption').textContent=q.symbol+' · '+q.currency+' · '+q.source+' · '+points.length+(points.length===1?' sampled price':' sampled prices')+' · '+state;
}
function updateTape(data){
  const select=el('tape-symbol'), previous=select.value;
  quoteRows=data.quotes;
  snapshotTime=Date.parse(data.as_of);
  snapshotReceived=performance.now();
  feedDisconnected=false;
  gapSeconds=Math.max(30,3*data.refresh_seconds);
  if(quoteRows.map(q=>q.symbol).join()!==Array.from(select.options,o=>o.value).join()){
    select.replaceChildren(...quoteRows.map(q=>new Option(q.symbol,q.symbol)));
    if(quoteRows.some(q=>q.symbol===previous))select.value=previous;
  }
  drawTape();syncTarget();
}
let targetVersion=0, targetSymbol='', targetExpiry;
function targetLabels(d){
  if(d.mode==='close')return ['At or above','Below'];
  return d.target>=d.reference_price?['At or above','Stayed below']:['At or below','Stayed above'];
}
function priceText(tag,text){const node=document.createElement(tag);node.textContent=text;return node;}
let autoBusy=false;
async function automaticPrices(){
  if(autoBusy||document.hidden||el('target-form').hidden)return;
  autoBusy=true;
  const out=el('auto-prices');
  try{
    const data=await api('/api/market/automatic-targets');
    const expanded=new Set([...out.querySelectorAll('details[open]')].map(node=>node.dataset.pair));
    const cards=data.pairs.map(pair=>{
      const card=document.createElement('article');
      const close=pair.events.find(e=>e.event==='close');
      const expired=Date.parse(pair.expires_at)<=Date.parse(data.as_of);
      card.append(priceText('strong',pair.symbol));
      if(!close||expired){
        card.append(priceText('p',pair.waiting?'Retrying Binance data…':'Waiting for a fresh check…'));
        return card;
      }
      const time=t=>new Date(t).toLocaleTimeString();
      card.append(priceText('p',time(pair.starts_at)+' → '+time(pair.expires_at)),
        priceText('strong',quantity(close.target)+' USDT'));
      const split=document.createElement('div');split.className='target-split';
      split.append(priceText('strong','Above '+targetPct(close.probability)),priceText('strong','Below '+targetPct(1-close.probability)));
      const bar=document.createElement('div'),fill=document.createElement('div');bar.className='target-bar';
      fill.style.width=100*close.probability+'%';bar.append(fill);
      const details=document.createElement('details');
      details.dataset.pair=pair.symbol;
      details.open=expanded.has(pair.symbol);
      details.append(priceText('summary','Targets & results'));
      const last=pair.last_result;
      if(last){
        details.append(priceText('p','Last check · '+stamp(last.deadline)),
          priceText('p',quantity(last.final_price)+' USDT · '+(last.hit?'at or above ':'below ')+quantity(last.target)),
          priceText('p','Original above estimate '+targetPct(last.probability)));
      }
      for(const event of pair.events.filter(e=>e.event!=='close')){
        details.append(priceText('p',targetPct(event.probability)+' chance of touching '+quantity(event.target)+' USDT'));
      }
      details.append(priceText('p',pair.checks+' recent closes scored'+(pair.brier==null?'':' · Brier error '+pair.brier.toFixed(4)+' (lower is better, 50/50 scores 0.2500)')));
      card.append(split,bar,priceText('p',close.learning.state==='active'?'Learning adjustment active':
        close.learning.state==='collecting'?'Based on '+close.learning.samples+'/20 prior live checks':
        close.learning.state==='testing'?close.learning.trials+'/10 trial checks':'No clear adjustment benefit'),details);
      return card;
    });
    out.replaceChildren(...cards);
  }catch{out.textContent='Automatic forecasts unavailable. Retrying…';}
  finally{autoBusy=false;}
}
setInterval(automaticPrices,15000);
async function checkOutcome(id,version,out){
  if(version!==targetVersion)return;
  out.textContent='Time is up. Checking one-second Binance trades…';
  try{
    const d=await api('/api/market/target-result?forecast_id='+encodeURIComponent(id));
    if(version!==targetVersion)return;
    if(d.hit!==null){
      const verdict=document.createElement('strong'), range=document.createElement('p');
      const labels=targetLabels(d);
      verdict.textContent=labels[d.hit?0:1]+' '+quantity(d.target)+' USDT · '+d.horizon_minutes+' min';
      range.textContent=d.symbol+' ended at '+quantity(d.final_price)+' USDT. Range '+quantity(d.low)+' – '+quantity(d.high)+'. Original odds for “'+labels[0]+'” were '+targetPct(d.forecast_probability)+'.';
      const status=document.createElement('p');
      status.textContent=d.eligible?'Saved for future estimates.':'Saved for review. An overlapping check already counts toward learning.';
      out.replaceChildren(verdict,range,status);
      return;
    }
    out.textContent='Waiting for complete Binance data. Missing prices never count as a miss.';
  }catch(error){
    if(version!==targetVersion)return;
    out.textContent='Could not verify the result yet. Retrying…';
  }
  targetExpiry=setTimeout(()=>checkOutcome(id,version,out),15000);
}
const targetPct=x=>x>0&&x<.001?'<0.1%':x<1&&x>.999?'>99.9%':(100*x).toFixed(1)+'%';
function showTarget(d,out){
  const pct=targetPct;
  const note=text=>{const p=document.createElement('p');p.textContent=text;return p;};
  const heading=document.createElement('strong');
  const price=quantity(d.target)+' USDT';
  out.replaceChildren();
  if(d.actual){
    const comparison=d.final_price>=d.target?'At or above ':'Below ';
    out.append(priceText('strong','Actual result · '+comparison+price+' at the end'),
      note(d.symbol+' · '+stamp(d.forecast_at)+' → '+stamp(d.expires_at)),
      note('Low '+quantity(d.low)+' · High '+quantity(d.high)+' · Final '+quantity(d.final_price)+' USDT'),
      note(d.low>d.target?'Stayed above the target.':d.high<d.target?'Stayed below the target.':'The target was within the traded range.'));
    return;
  }
  if(d.forecast_method==='already_reached'){
    out.append(note(d.symbol+' traded at your target of '+price+' at '+stamp(d.reference_at)+'.'));
    return;
  }
  heading.textContent=price+' · '+(d.mode==='close'?'At the end of ':'Any time during ')+d.horizon_minutes+' min';
  const split=document.createElement('div'), yes=document.createElement('strong'), no=document.createElement('strong');
  split.className='target-split';
  const labels=targetLabels(d);
  yes.textContent=pct(d.forecast_probability)+' '+labels[0];
  no.textContent=pct(d.forecast_miss_probability)+' '+labels[1];
  split.append(yes,no);
  const bar=document.createElement('div'), fill=document.createElement('div');
  bar.className='target-bar';fill.style.width=(d.forecast_probability*100)+'%';bar.append(fill);
  const details=document.createElement('details'), summary=document.createElement('summary');
  summary.textContent='How the base estimate performed';
  const directionOnly=d.forecast_method==='prior_direction';
  details.append(summary,note(directionOnly?'This check uses the previous completed candle’s direction and seven days of Binance price history. Sparse data pulls the estimate toward 50/50.':'The estimate uses seven days of Binance prices. It gives more weight to periods with similar price movement over the preceding hour. Sparse matches lean toward the weekly rate.'));
  const v=d.validation;
  if(v){
    const comparison=v.brier_score<v.baseline_brier_score?'lower than':v.brier_score>v.baseline_brier_score?'higher than':'equal to';
    details.append(note('In '+v.samples+' historical checks, forecast error was '+comparison+(directionOnly?' a 50/50 estimate.':' the simple rate using earlier windows.')+' Each check used only data available before that window.'),
      row('Brier score · lower is better',v.brier_score.toFixed(4)),row(directionOnly?'50/50 score':'Simple rate score',v.baseline_brier_score.toFixed(4)));
  }
  details.append(note('Completed windows from '+stamp(d.history_start)+' to '+stamp(d.history_end)+'. The replay uses candle opens. A live check may start between candles.'));
  out.append(heading,split,bar,note('Binance reference: '+quantity(d.reference_price)+' USDT at '+stamp(d.reference_at)),
    note('Tracking '+stamp(d.forecast_at||d.reference_at)+' → '+stamp(d.expires_at)),
    note('The same move occurred in '+d.touches+' of '+d.samples+' historical windows ('+pct(d.touch_frequency)+').'));
  if(d.start_at)out.append(note('Historical examples approximate the wait before your window to the nearest minute ('+d.lead_minutes+' min). Only trades inside the exact window decide the result.'));
  if(d.horizon_minutes===5&&!directionOnly)details.append(note('Five-minute checks use each candle’s high and low to measure volatility. The most recent 15 minutes carry half the weight.'));
  const l=d.learning;
  if(l){
    const progress={collecting:'Learning from live checks · '+l.samples+'/'+l.warmup+' completed',
      testing:'Testing an adjustment · '+l.trials+'/'+l.trial_minimum+' scored',
      active:'Adjusted from '+pct(l.base_probability)+' using '+l.samples+' completed checks',
      uncertain:'Keeping the base estimate. No clear adjustment benefit yet.',
      base_better:'Keeping the base estimate. The adjustment did not reduce error.'};
    out.append(note(progress[l.state]));
    details.append(note('Learning uses non-overlapping checks for this pair, direction and time limit. Each outcome is verified after the deadline, even if you close this page while the host is running.'));
    if(l.trials>=l.trial_minimum)details.append(row('Live checks · base error',l.base_brier.toFixed(4)),row('Live checks · adjusted error',l.candidate_brier.toFixed(4)));
  }
  if(Math.min(d.touches,d.samples-d.touches)<5)out.append(note('Very few examples of one outcome. Treat this estimate as uncertain.'));
  else if(!directionOnly&&d.volatility_match_weight<20)out.append(note('Few periods matched the latest volatility. The weekly rate carries more weight here.'));
  if(v&&v.brier_score>v.baseline_brier_score)out.append(note(directionOnly?'A 50/50 prediction had lower error in this replay.':'The simple historical rate had lower error in this replay.'));
  out.append(details);
  const duration=Date.parse(d.expires_at)-Date.parse(d.calculated_at);
  const version=targetVersion;
  targetExpiry=setTimeout(()=>checkOutcome(d.forecast_id,version,out),Math.max(0,duration));
}
function resetTarget(){
  clearTimeout(targetExpiry);
  targetVersion++;
  el('target-out').textContent='';
  el('target-form').querySelector('button').disabled=false;
}
function syncTarget(){
  const symbol=el('tape-symbol').value;
  if(symbol!==targetSymbol){
    targetSymbol=symbol;resetTarget();el('target-price').value='';
  }
  const form=el('target-form'), wasHidden=form.hidden;
  form.hidden=!['BTC/USDT','ETH/USDT','SOL/USDT'].includes(symbol);
  if(wasHidden&&!form.hidden)automaticPrices();
}
el('target-price').oninput=resetTarget;
el('target-mode').onchange=resetTarget;
el('target-from').oninput=el('target-to').oninput=resetTarget;
el('target-minutes').onchange=()=>{
  resetTarget();
  const custom=el('target-minutes').value==='custom';
  el('target-times').hidden=!custom;
  el('target-from').required=el('target-to').required=custom;
  if(!custom)return;
  el('target-zone').textContent=Intl.DateTimeFormat().resolvedOptions().timeZone+' · Choose 1–120 minutes. Use a completed window for actual prices, or a future window ending within four hours.';
  const local=t=>new Date(t-new Date(t).getTimezoneOffset()*60000).toISOString().slice(0,16);
  const from=Math.ceil(Date.now()/60000)*60000+60000;
  el('target-from').value=local(from);el('target-to').value=local(from+300000);
};
el('target-form').onsubmit=async event=>{
  event.preventDefault();
  const target=el('target-price').valueAsNumber, out=el('target-out');
  if(!(Number.isFinite(target)&&target>0)){out.textContent='Enter a price greater than zero.';return;}
  clearTimeout(targetExpiry);
  const version=++targetVersion, button=el('target-form').querySelector('button');
  const query=new URLSearchParams({symbol:targetSymbol,target:String(target),mode:el('target-mode').value});
  const minutes=el('target-minutes').value;
  if(minutes==='custom'){
    const start=Date.parse(el('target-from').value), end=Date.parse(el('target-to').value);
    if(!(end>start&&end-start<=7200000)){out.textContent='Choose a window of 1 to 120 minutes.';return;}
    query.set('start_at',new Date(start).toISOString());query.set('end_at',new Date(end).toISOString());
  }else query.set('minutes',minutes);
  button.disabled=true;out.textContent='Checking completed price windows…';
  try{
    const d=await api('/api/market/target-frequency?'+query,undefined,60000);
    if(version!==targetVersion)return;
    showTarget(d,out);
  }catch(error){if(version===targetVersion)out.textContent='Estimate unavailable. '+error.message;}
  finally{if(version===targetVersion)button.disabled=false;}
};
el('tape-symbol').onchange=()=>{drawTape();syncTarget();};el('tape-window').onchange=drawTape;
let quotesBusy=false;
function renderQuoteTable(){
  const labels={closed:'Session closed',delayed:'Provider delayed',disconnected:'Disconnected · last known price',unavailable:'Waiting for provider'};
  el('quotes').replaceChildren(...quoteRows.map(q=>{
    const fresh=q.transport==='stream'?'Exchange trade stream':'Recent provider quote';
    const status=feedDisconnected?'Feed disconnected':q.error||(q.state==='fresh'?fresh:labels[q.state]||q.state);
    return cells([q.symbol,q.price===null?'Unavailable':q.currency+' '+quantity(q.price),stamp(q.observed_at),[q.source,status].filter(Boolean).join(' · ')]);
  }));
}
async function refreshQuotes(){
  if(quotesBusy)return;
  quotesBusy=true;
  try{
    const data=await api('/api/quotes');
    updateTape(data);
    renderQuoteTable();
    const good=quoteRows.filter(q=>['fresh','closed'].includes(q.state)).length;
    el('quote-state').textContent=good+' / '+quoteRows.length+' reporting';
    el('quote-note').textContent='Public quote polling every '+data.refresh_seconds+' s · '+(data.stream_status?'Trade stream: '+data.stream_status+' · ':'')+data.note+(data.omitted_symbols?' Showing the first '+quoteRows.length+' configured instruments; '+data.omitted_symbols+' more are outside this bounded watchlist.':'');
    const sources=[...new Set(quoteRows.map(q=>q.source).filter(Boolean))];
    el('quote-updated').textContent='Feed checked: '+stamp(data.last_attempt_at)+(sources.length?' · source: '+sources.join(', '):'');
    el('quote-state').classList.remove('error');
  }catch(e){
    feedDisconnected=true;
    renderQuoteTable();
    drawTape();
    el('quote-state').textContent='Feed disconnected';
    el('quote-state').classList.add('error');
    el('quote-updated').textContent=e.message+' · displayed prices are last known observations.';
    el('quote-note').textContent='Waiting to reconnect to the market feed.';
  }finally{quotesBusy=false;}
}
let catalog=null, catalogBusy=false;
function catalogOptions(node,items){
  const selected=node.value;
  node.replaceChildren(...items.map(([value,label])=>new Option(label,value)));
  if(items.some(([value])=>value===selected))node.value=selected;
}
function renderCatalog(){
  if(!catalog)return;
  const family=catalog.algorithms.find(a=>a.family===el('catalog-family').value);
  const symbol=el('catalog-symbol').value, results=catalog.observations[symbol]||{};
  const group=catalog.strategies.filter(s=>s.family===family.family);
  const filter=el('catalog-filter').value;
  const variants=group.filter(s=>{
    const observation=results[s.id];
    if(filter==='passed')return observation?.promotion_approved===true;
    if(filter==='failed')return observation?.promotion_approved===false;
    if(filter==='checked')return Boolean(observation);
    if(filter==='unchecked')return !observation;
    return true;
  });
  catalogOptions(el('catalog-strategy'),variants.map(s=>[s.id,s.profile+' / '+s.confirmation]));
  el('catalog-strategy').disabled=!variants.length;
  el('catalog-status').textContent=catalog.strategies.length+' strategies across '+catalog.algorithms.length+' methods. '+
    (symbol?Object.keys(results).length+' checked for '+symbol+'.':'Research has not recorded a catalog check yet.');
  if(!variants.length){
    el('algorithms').textContent='No variants match this filter for '+family.name+'. Select All variants to browse the method.';
    return;
  }
  const variant=variants.find(s=>s.id===el('catalog-strategy').value);
  const observed=results[variant.id], params=variant.parameters;
  const rules=document.createElement('p'), link=document.createElement('a');
  rules.textContent='Standard method: '+family.rules;
  link.href=family.source;link.textContent='Method reference';link.target='_blank';link.rel='noopener';
  const windows=({roc:[params.long_window],cci:[params.long_window],aroon:[params.long_window],chaikin_money_flow:[params.long_window],bollinger:[params.long_window],
    breakout:[params.breakout_lookback,params.short_window]})[variant.family]||[params.short_window,params.long_window];
  el('algorithms').replaceChildren(rules,link,row('Variant windows (bars)',windows.join(' / ')),
    row('Additional entry rule',variant.confirmation),row('Strategy ID',variant.id));
  if(observed){
    el('algorithms').append(row('Paper validation at last check',observed.promotion_reason || 'Verdict was not recorded for this check'),
      row('Last research check',stamp(observed.checked_at)),
      row('Input data',observed.source+' / '+observed.interval),
      row('Walk-forward result',observed.validation_return==null?'Insufficient validation history':
        (observed.validation_return*100).toFixed(2)+'% / '+observed.validation_trades+' trades'));
  }else el('algorithms').append(row('Walk-forward result','Awaiting a catalog check'));
}
async function loadAlgorithms(){
  if(catalogBusy)return;catalogBusy=true;
  try{
    catalog=await api('/api/strategies/catalog');
    catalogOptions(el('catalog-family'),catalog.algorithms.map(a=>[a.family,a.name]));
    catalogOptions(el('catalog-symbol'),Object.keys(catalog.observations).sort().map(s=>[s,s]));
    renderCatalog();
  }catch(e){el('catalog-status').textContent='Catalog refresh failed: '+e.message;}
  finally{catalogBusy=false;}
}
for(const id of ['catalog-family','catalog-strategy','catalog-symbol','catalog-filter'])el(id).onchange=renderCatalog;
el('catalog-panel').ontoggle=()=>{if(el('catalog-panel').open)loadAlgorithms();};
let walletRequest=0;
async function readWallets(){
  const version=++walletRequest;
  try{
    const {wallets}=await api('/api/wallets',undefined,30000);
    if(version!==walletRequest)return;
    el('wallet-note').textContent=wallets.length?'Last successful check shown for each address.':'No public addresses are being watched.';
    el('wallet-list').replaceChildren(...wallets.map(w=>{
      const card=document.createElement('div'),address=document.createElement('p');
      address.textContent=w.address;address.style.overflowWrap='anywhere';
      card.append(row(w.label||w.network,w.balance===undefined?'Balance unavailable':w.balance+' '+w.network),address);
      const info=document.createElement('p');
      info.textContent=[w.state==='ready'?'Updated':w.state==='stale'?'Stale balance':'Providers unavailable',w.checked_at?stamp(w.checked_at):'',w.source?new URL(w.source).hostname:'',w.pending_change!==undefined?'Pending change '+w.pending_change+' BTC':''].filter(Boolean).join(' · ');
      card.append(info);
      if(document.documentElement.dataset.view!=='viewer'){
        const button=document.createElement('button');button.textContent='Remove';button.onclick=()=>editWallet('/api/wallets/remove',{network:w.network,address:w.address},button);card.append(button);
      }return card;
    }));
  }catch(e){if(version===walletRequest)el('wallet-note').textContent='Unable to refresh balances · '+e.message;}
}
async function editWallet(path,item,button){
  button.disabled=true;
  try{await api(path,item);if(path==='/api/wallets')el('wallet-form').reset();await readWallets();}
  catch(e){el('wallet-note').textContent='Watchlist change failed · '+e.message;}
  finally{button.disabled=false;}
}
el('wallet-form').onsubmit=e=>{e.preventDefault();editWallet('/api/wallets',{network:el('wallet-net').value,address:el('wallet-address').value.trim(),label:el('wallet-label').value.trim()},e.target.querySelector('button'));};
el('wallet-refresh').onclick=readWallets;readWallets();setInterval(()=>{if(!document.hidden)readWallets();},60000);
refreshQuotes();setInterval(()=>{if(!document.hidden)refreshQuotes();},5000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshQuotes();});
el('refresh').onclick=()=>{refresh();refreshQuotes();if(el('catalog-panel').open)loadAlgorithms();};el('trade').onclick=()=>action('trade');el('research').onclick=()=>action('research');refresh();setInterval(()=>{if(!document.hidden&&!actionBusy)refresh();},30000);
</script></html>'''
