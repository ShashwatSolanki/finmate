import { useEffect, useState, type FormEvent } from "react";
import { Link, NavLink, useSearchParams } from "react-router-dom";
import { ArrowLeft, ArrowUpRight, Pencil, Trash2 } from "lucide-react";
import Decimal from "decimal.js";
import { apiFetch, authHeaders, authHeadersMultipart, readApiError, type ChatMessage, type StructuredInvoice } from "../lib/api";
import { useAuth } from "../lib/auth";
import { summary, health, localDay, nextBill, goalDate, budgetSpend, type Tx, type Budget, type Plan } from "../lib/finance";

const pages:Record<string,string> = {dashboard:"Dashboard", transactions:"Transactions", plans:"Budgets & goals", receipts:"Receipts", portfolio:"Portfolio"};
export function FinanceNav() {
  return <nav aria-label="Finance"><Link to="/chat"><ArrowLeft/>Chat</Link>{Object.entries(pages).map(([id,name])=><NavLink key={id} to={"/"+id}>{name}</NavLink>)}</nav>;
}
type RecordRow = Tx|Plan|Budget;
type Receipt = ChatMessage & {session_id:string};
type Kind = Plan["kind"] | "budget" | "entry";
const names:Record<Kind,string> = {budget:"Category budget",goal:"Savings goal",bill:"Recurring payment",asset:"Asset",liability:"Liability",entry:"Transaction"};
const amount = (v:Decimal.Value) => new Decimal(v).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g,",");
const pathFor = (kind:Kind) => kind === "entry" ? "/transactions" : kind === "budget" ? "/budgets" : "/finance/plans";
const kindFor = (row:RecordRow):Kind => "kind" in row ? row.kind : "limit_amount" in row ? "budget" : "entry";

function Editor({row, kind, currency, save, cancel, busy}:{
  row?:RecordRow; kind:Kind; currency:string; save:(e:FormEvent<HTMLFormElement>)=>void; cancel:()=>void; busy:boolean;
}) {
  const today = localDay();
  const plan = row && "kind" in row ? row : null;
  const tx = row && "occurred_on" in row ? row : null;
  const budget = row && "limit_amount" in row ? row : null;
  const value = budget?.limit_amount ?? plan?.amount ?? tx?.amount;
  return <form className="finance-card record-editor" onSubmit={save}>
    <h2>{row ? "Edit" : "New"} {names[kind].toLowerCase()}</h2>
    {kind === "entry" && <>
      <label>Description<input name="description" defaultValue={tx?.description ?? ""}/></label>
      <label>Date<input type="date" name="occurred_on" required defaultValue={tx?.occurred_on || today}/></label>
      <label>Type<select name="direction" defaultValue={tx && +tx.amount > 0 ? "+" : "-"}><option value="-">Expense</option><option value="+">Income</option></select></label>
    </>}
    {kind === "entry" || kind === "budget" ? <label>Category<input name="category" maxLength={64} required={kind==="budget"} defaultValue={tx?.category ?? budget?.category ?? ""} placeholder="Food"/></label>
      : <label>Name<input name="name" required maxLength={100} defaultValue={plan?.name}/></label>}
    <label>{kind==="goal" ? "Target" : kind==="budget" ? "Limit" : "Amount"}<input name={budget || kind==="budget" ? "limit_amount":"amount"} type="number" min="0.01" step="0.01" required defaultValue={value ? new Decimal(value).abs().toFixed(2) : ""}/></label>
    <label>Currency<input name="currency" pattern="[A-Za-z]{3,8}" required defaultValue={row?.currency || currency}/></label>
    {kind==="goal" && <>
      <label>Saved so far<input name="saved" type="number" min="0" step=".01" required defaultValue={plan?.saved ?? "0"}/></label>
      <label>Monthly contribution<input name="monthly" type="number" min="0" step=".01" required defaultValue={plan?.monthly ?? "0"}/></label>
    </>}
    {kind==="bill" && <>
      <label>First due date<input type="date" name="due_date" required defaultValue={plan?.due_date || today}/></label>
      <label>Repeats<select name="cadence" defaultValue={plan?.cadence || "monthly"}>
        <option value="weekly">Weekly</option><option value="monthly">Monthly</option>
        <option value="quarterly">Quarterly</option><option value="yearly">Yearly</option>
      </select></label>
    </>}
    {kind==="budget" && <>
      <label>Starts<input type="date" name="period_start" required defaultValue={budget?.period_start || today.slice(0,8)+"01"}/></label>
      <label>Ends<input type="date" name="period_end" required defaultValue={budget?.period_end || localDay(new Date(+today.slice(0,4),+today.slice(5,7),0))}/></label>
    </>}
    <div><button className="btn-primary" disabled={busy}>Save</button> <button type="button" disabled={busy} onClick={cancel}>Cancel</button></div>
  </form>;
}

function Dashboard({rows,plans,budgets,currency,month}:{rows:Tx[];plans:Plan[];budgets:Budget[];currency:string;month:string}) {
  const data = summary(rows,plans,currency,month);
  const rating = health(data,budgets,rows,currency,month);
  const bills = plans.filter(p => p.currency===currency && p.kind==="bill" && p.due_date)
    .map(p=>({...p, next:nextBill(p.due_date!,localDay(),p.cadence)})).sort((a,b)=>a.next.localeCompare(b.next));
  const recorded = data.income.gt(0) || data.expenses.gt(0);
  return <>
    <div className="metrics">{[["Recorded income",data.income],["Recorded expenses",data.expenses],["Net cash flow",data.net],["Net worth today",data.worth]].map(([label,v],idx)=>
      <section key={String(label)}><small>{String(label)}</small><strong>{v && (idx===3 || recorded) ? currency+" "+amount(v as Decimal) : "—"}</strong></section>)}</div>
    <div className="finance-grid">
      <section className="finance-card"><h2>Where it went</h2>
        {data.categories.map(([key,v])=><div className="category-bar" key={key}><span>{key}</span><b>{amount(v)}</b>
          <progress aria-label={key} max={data.expenses.toNumber()} value={v.toNumber()}/></div>)}
        {!data.categories.length && <p>No expenses recorded for this month and currency.</p>}
        <Link to="/transactions">View transactions <ArrowUpRight/></Link>
      </section>
      <section className="finance-card"><h2>Financial health</h2>
        <strong className="score">{rating == null ? "—" : rating.score+" / 100"}</strong>
        <p>{rating == null ? "Record both income and expenses to see a score." : "Recorded savings rate · "+data.net.div(data.income).mul(100).toFixed(1)+"%"}</p>
        {rating && <p>{rating.count ? rating.within+" of "+rating.count+" monthly budgets within limit" : "Based on savings alone. No full-month budgets found."}</p>}
        <small>Illustrative only. Savings earn 0 points at break-even and 100 at 20% or above. {rating?.count ? "Savings count for 70% and the share of budgets within limit for 30%. " : ""}Incomplete records can skew this score.</small>
      </section>
      <section className="finance-card"><h2>Upcoming bills</h2>
        {bills.length ? bills.map(p=><p key={p.id}>{p.next} · {p.name} · {amount(p.amount)} · {p.cadence}</p>) : <p>No recurring payments added in {currency}.</p>}
        <Link to="/plans">Manage plans <ArrowUpRight/></Link>
      </section>
      <section className="finance-card"><h2>Expenses to review</h2>
        {data.alerts.length ? data.alerts.map(r=><p key={r.id}>{r.occurred_on} · {r.description || r.category} · {amount(r.amount)}</p>) : <p>No unusually large payments identified.</p>}
        <small>Flags expenses over twice the category median using at least three earlier payments before this month.</small>
        {data.increases.map(r=><p key={r.category}>{r.category} rose {r.percent.toString()}% from {amount(r.prior)} last month to {amount(r.current)}.</p>)}
        <small>Also flags category totals up at least 50% from the previous calendar month when both months have entries.</small>
      </section>
    </div>
    <small>Net worth uses the latest assets and liabilities you entered under Budgets & goals. Portfolio holdings are excluded. Monthly figures reflect saved records only.</small>
  </>;
}

export default function FinancePage({view}:{view:string}) {
  const {token} = useAuth();
  const [rows,setRows] = useState<Tx[]>([]);
  const [plans,setPlans] = useState<Plan[]>([]);
  const [budgets,setBudgets] = useState<Budget[]>([]);
  const [receipts,setReceipts] = useState<Receipt[]>([]);
  const [editor,setEditor] = useState<{kind:Kind;row?:RecordRow}>();
  const [currency,setCurrency] = useState("INR");
  const [month,setMonth] = useState(localDay().slice(0,7));
  const [query,setQuery] = useState("");
  const [csv,setCsv] = useState("");
  const [busy,setBusy] = useState(true);
  const [notice,setNotice] = useState("");
  const [error,setError] = useState("");
  const [limit,setLimit] = useState(50);
  const [params] = useSearchParams();
  const [type,setType] = useState(params.get("type")==="debit" ? "debit" : "");
  const [filter,setFilter] = useState(params.get("currency") || "");
  const [start,setStart] = useState(params.get("start") || "");
  const [end,setEnd] = useState(params.get("end") || "");
  async function request(path:string,method="GET",payload?:unknown) {
    const multipart = payload instanceof FormData;
    const res = await apiFetch("/api"+path,{method,headers:multipart ? authHeadersMultipart(token) : authHeaders(token),
      body:multipart ? payload : JSON.stringify(payload)});
    if (!res.ok) throw new Error(await readApiError(res,"Could not complete the request."));
    return res.status === 204 ? null : res.json();
  }
  async function refresh() {
    if (view==="receipts") {setReceipts(await request("/finance/receipts")); return;}
    const [transactions, records, limits] = await Promise.all([request("/transactions"),request("/finance/plans"),request("/budgets")]);
    setRows(transactions); setPlans(records); setBudgets(limits);
    if (!rows.length && !plans.length) setCurrency(transactions[0]?.currency || records[0]?.currency || "INR");
  }
  async function perform(task:()=>Promise<void>) {
    setBusy(true); setError(""); setNotice("");
    try { await task(); } catch(e) {setError(e instanceof Error ? e.message : "Please try again.");}
    finally {setBusy(false);}
  }
  useEffect(()=>{ if (token) void perform(refresh); },[token]);
  function save(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!editor) return;
    const {kind,row} = editor;
    const values = Object.fromEntries(new FormData(e.currentTarget)) as Record<string,string>;
    if (kind==="entry") {
      if (values.direction==="-") values.amount = "-"+values.amount;
      delete values.direction;
    } else if (kind!=="budget") values.kind = kind;
    void perform(async()=>{
      await request(pathFor(kind)+(row ? "/"+row.id : ""),row ? kind==="budget" ? "PATCH" : "PUT" : "POST",values);
      setEditor(undefined); setNotice("Saved."); await refresh();
    });
  }
  function actions(row:RecordRow) {
    const kind=kindFor(row);
    return <div className="row-actions"><button disabled={busy} aria-label="Edit" onClick={()=>{
      setEditor({kind,row}); window.scrollTo({top:0,behavior:"smooth"});
    }}><Pencil/></button><button disabled={busy} aria-label="Delete" onClick={()=>{
      if(window.confirm("Delete this "+names[kind].toLowerCase()+"?")) void perform(async()=>{
        await request(pathFor(kind)+"/"+row.id,"DELETE");
        if (editor?.row?.id===row.id) setEditor(undefined);
        await refresh();
      });
    }}><Trash2/></button></div>;
  }
  const currencies = [...new Set(["INR",currency,filter,...[...rows,...plans].map(r=>r.currency)].filter(Boolean))];
  const filtered = rows.filter(r=>(!filter || r.currency===filter) && (!type || (type==="debit" ? +r.amount<0 : +r.amount>0))
    && (!start || r.occurred_on >= start) && (!end || r.occurred_on <= end)
    && [r.category,r.description,r.occurred_on,r.amount,r.currency].join(" ").toLowerCase().includes(query.toLowerCase()));
  return <main className="finance">
    <FinanceNav/>
    <header><h1>{pages[view]}</h1>
      {view==="dashboard" && <><input aria-label="Month" type="month" value={month} onChange={e=>e.target.value && setMonth(e.target.value)}/>
        <select aria-label="Currency" value={currency} onChange={e=>setCurrency(e.target.value)}>{currencies.map(c=><option key={c}>{c}</option>)}</select></>}
      {view==="transactions" && <><Link to="/settings#transactions">Import CSV</Link><button className="btn-primary" onClick={()=>setEditor({kind:"entry"})}>+ Transaction</button></>}
    </header>
    {view==="plans" && <div className="finance-tools">{(Object.keys(names) as Kind[]).filter(k=>k!=="entry").map(kind=>
      <button className="btn-secondary" key={kind} onClick={()=>setEditor({kind})}>+ {names[kind]}</button>)}</div>}
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">Working…</p>}
    {notice && <p role="status">{notice}</p>}
    {editor && <Editor key={editor.kind+(editor.row?.id || "")} {...editor} save={save} cancel={()=>setEditor(undefined)} currency={currency} busy={busy}/>}
    {view==="dashboard" && !busy && !error && <Dashboard rows={rows} plans={plans} budgets={budgets} currency={currency} month={month}/>}
    {view==="transactions" && <>
      <details className="finance-card"><summary>Review a bank statement PDF</summary>
        <p>Use a text PDF with debit and credit columns or signed amounts. Check the dates, currency and signs before saving. Negative amounts are expenses.</p>
        <label>Default currency<input disabled={busy} value={currency} maxLength={8} onChange={e=>setCurrency(e.target.value.toUpperCase())}/></label>
        <input aria-label="Statement PDF" type="file" accept=".pdf" disabled={busy} onChange={e=>{
          const file=e.target.files?.[0]; if(!file)return;
          e.target.value=""; setCsv("");
          void perform(async()=>{
            const form=new FormData(); form.append("file",file);
            const data=await request("/finance/statement?currency="+encodeURIComponent(currency),"POST",form);
            setCsv(data.csv_text); setNotice(data.count+" candidate rows · "+data.skipped+" skipped. Check for missing rows.");
          });
        }}/>
        {csv && <><textarea aria-label="Review statement rows" value={csv} rows={7} onChange={e=>setCsv(e.target.value)}/>
          <button className="btn-primary" disabled={busy} onClick={()=>void perform(async()=>{
            const result=await request("/transactions/import/csv","POST",{csv_text:csv,default_currency:currency});
            setNotice(result.imported_count+" saved · "+result.skipped_count+" skipped. "+(result.already_imported ? "Already imported." : result.sample_errors.join(" ")));
            if(!result.skipped_count) setCsv(""); await refresh();
          })}>Import reviewed rows</button></>}
      </details>
      <div className="finance-tools"><input type="search" placeholder="Search entries or dates…" aria-label="Search transactions" value={query} onChange={e=>setQuery(e.target.value)}/>
        <select aria-label="Filter currency" value={filter} onChange={e=>setFilter(e.target.value)}><option value="">All currencies</option>{currencies.map(c=><option key={c}>{c}</option>)}</select>
        <select aria-label="Filter type" value={type} onChange={e=>setType(e.target.value)}><option value="">All entries</option><option value="debit">Expenses</option><option value="credit">Income</option></select></div>
      <div className="finance-tools">
        <label>From<input type="date" value={start} max={end || undefined} onChange={e=>setStart(e.target.value)}/></label>
        <label>Through<input type="date" value={end} min={start || undefined} onChange={e=>setEnd(e.target.value)}/></label>
        <button onClick={()=>{setStart("");setEnd("");setType("");setFilter("");setQuery("");}}>Clear filters</button>
      </div>
      <section className="finance-card">{filtered.slice(0,limit).map(r=><div className="ledger-row" key={r.id}>
        <div><strong>{r.description || r.category || "Transaction"}</strong><small>{r.occurred_on} · {r.category || "Uncategorized"}</small></div>
        <b>{r.currency} {amount(r.amount)}</b>{actions(r)}</div>)}
        {!filtered.length && !busy && !error && <p>No matching transactions.</p>}
        {filtered.length>limit && <button onClick={()=>setLimit(limit+50)}>Show more</button>}
      </section>
    </>}
    {view==="plans" && <div className="finance-grid">
      {budgets.map(b=>{
        const used=budgetSpend(b,rows);
        return <section className="finance-card" key={b.id}><small>Budget · {b.period_start} to {b.period_end}</small><h2>{b.category}</h2>
          {b.currency ? <><progress aria-label={b.category} max={+b.limit_amount} value={used.toNumber()}/>
            <p>{b.currency} {amount(used)} of {amount(b.limit_amount)} {used.gt(b.limit_amount) && "· Over budget"}</p>
            <small>Matches this category name exactly, ignoring case.</small></> : <p>Edit to confirm the currency for this budget.</p>}{actions(b)}</section>;
      })}
      {plans.map(p=><section className="finance-card" key={p.id}><small>{names[p.kind]}</small><h2>{p.name}</h2><b>{p.currency} {amount(p.amount)}</b>
        {p.kind==="bill" && p.due_date && <p>Next due {nextBill(p.due_date,localDay(),p.cadence)} · {p.cadence}</p>}
        {p.kind==="goal" && <><progress aria-label={p.name} max={+p.amount} value={+p.saved}/><p>{amount(p.saved)} saved · {amount(p.monthly)} monthly</p><small>{goalDate(p,localDay())} assuming monthly contributions and no interest.</small></>}
        {actions(p)}</section>)}
      {!budgets.length && !plans.length && !busy && <p>Add a spending limit, a savings goal, a bill or a balance above. Plans never create payments.</p>}
    </div>}
    {view==="receipts" && <>
      <input type="search" placeholder="Find a vendor, receipt or date…" aria-label="Search receipts" value={query} onChange={e=>setQuery(e.target.value)}/>
      <div className="finance-grid">{receipts.filter(r=>[r.content,r.metadata?.invoice_payload].join(" ").toLowerCase().includes(query.toLowerCase())).map(r=>{
        let bill:Partial<StructuredInvoice> = {};
        try {bill=JSON.parse(r.metadata?.invoice_payload || "{}") || {};} catch { /* older attachment */ }
        return <section className="finance-card" key={r.id}><small>{bill.invoice_date || r.created_at.slice(0,10)} · {r.metadata?.transaction_id ? "Expense saved" : "Receipt only"}</small>
          <h2>{bill.vendor_name || bill.invoice_number || "Receipt"}</h2><b>{bill.currency} {bill.total}</b>
          <Link to={"/chat?session="+r.session_id+"#"+r.id}>Open in chat <ArrowUpRight/></Link></section>;
      })}</div>
      {!receipts.length && !busy && <p>Upload a receipt in chat to find it here.</p>}
    </>}
  </main>;
}
