import { useState } from "react";
import Decimal from "decimal.js";
import { Link } from "react-router-dom";

type Entry = [string,string,string];

function entries(raw?:string):Entry[] {
  try {
    const rows = JSON.parse(raw || "[]");
    if (!Array.isArray(rows)) return [];
    return rows.filter(r => Array.isArray(r) && r.length === 3 && r.every(v => typeof v === "string")
      && /^[A-Z]{3,8}$/.test(r[0]) && /^\d+(\.\d+)?$/.test(r[2]) && Number.isFinite(+r[2]) && +r[2] > 0);
  } catch { return []; }
}

export default function SpendingChart({metadata}:{metadata:Record<string,string>}) {
  const [selected,select] = useState("");
  const [percent,setPercent] = useState(false);
  const rows = entries(metadata.chart);
  const codes = [...new Set(rows.map(r=>r[0]))];
  const code = codes.includes(selected) ? selected : codes[0];
  if (!code) return null;
  const group = rows.filter(r=>r[0]===code);
  const total = group.reduce((sum,r)=>sum.plus(r[2]),new Decimal(0));
  const date = [metadata.period_start,metadata.period_end].filter((d,i,a)=>d && a.indexOf(d)===i).join(" – ");
  const format = (n:string) => new Decimal(n).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g,",");
  const label = metadata.category ? group[0][1] : "Recorded expenses";
  return <section className="spending-card" aria-label="Recorded spending">
    <div className="spend-heading"><div><small>{label} · {date}</small><strong>{code} {format(total.toString())}</strong></div>
      {codes.length > 1 && <select aria-label="Chart currency" value={code} onChange={e=>select(e.target.value)}>
        {codes.map(c=><option key={c}>{c}</option>)}</select>}
    </div>
    {group.length>1 && <>
      <div className="spend-controls">By category
        <button aria-pressed={percent} onClick={()=>setPercent(!percent)}>{percent ? "Show amounts" : "Show shares"}</button>
      </div>
      {group.map(([,category,value],idx)=>{
        const share = new Decimal(value).div(total).times(100);
        return <div key={idx} className="category-bar">
          <span>{category}</span><b>{percent ? share.toFixed(1)+"%" : format(value)}</b>
          <progress value={share.toNumber()} max={100} aria-label={category} title={share.toFixed(1)+"% of "+code+" spending"}/>
        </div>;
      })}
    </>}
    <Link to={"/transactions?"+new URLSearchParams({currency:code,start:metadata.period_start||"",end:metadata.period_end||"",type:"debit"})}>View expenses for this period →</Link>
  </section>;
}
