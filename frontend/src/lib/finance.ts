import Decimal from "decimal.js";

export type Tx = {id:string; amount:string; currency:string; category:string|null; description:string|null; occurred_on:string};
export type Budget = {id:string; category:string; currency:string|null; limit_amount:string; period_start:string; period_end:string};
export type Plan = {id:string; kind:"goal"|"bill"|"asset"|"liability"; name:string; amount:string; currency:string; saved:string; monthly:string; due_date:string|null};

export function localDay(d = new Date()) {
  return [d.getFullYear(),String(d.getMonth()+1).padStart(2,"0"),String(d.getDate()).padStart(2,"0")].join("-");
}
export function shiftMonth(day:string, n:number) {
  const [year, month, date] = day.split("-").map(Number);
  const end = new Date(year, month+n, 0);
  return localDay(new Date(year,month+n-1,Math.min(date,end.getDate())));
}
export function nextBill(first:string, today:string) {
  if (first >= today) return first;
  const n = (+today.slice(0,4)- +first.slice(0,4))*12 + +today.slice(5,7)- +first.slice(5,7);
  return shiftMonth(first,n + Number(shiftMonth(first,n) < today));
}
export function goalDate(plan:Plan,today:string) {
  const remaining = new Decimal(plan.amount).minus(plan.saved);
  if (remaining.lte(0)) return "Goal reached";
  if (+plan.monthly <= 0) return "Add a monthly contribution";
  const months = remaining.div(plan.monthly).ceil().toNumber();
  return months > 1200 ? "More than 100 years" : "Projected " + shiftMonth(today, months);
}
export function budgetSpend(b:Budget, rows:Tx[]) {
  return rows.reduce((sum,r) => r.currency === b.currency && r.occurred_on >= b.period_start && r.occurred_on <= b.period_end
    && (r.category || "Uncategorized").trim().toLowerCase() === b.category.trim().toLowerCase() && +r.amount < 0
    ? sum.minus(r.amount) : sum, new Decimal(0));
}
export function summary(rows:Tx[], plans:Plan[], currency:string, month:string) {
  const same = rows.filter(r => r.currency === currency);
  const categories = new Map<string,Decimal>();
  const alerts:Tx[] = [];
  let income = new Decimal(0), expenses = new Decimal(0);
  const history = new Map<string,number[]>();
  for (const row of same) {
    if (row.occurred_on.slice(0,7) >= month || +row.amount >= 0) continue;
    const key = (row.category || "Uncategorized").toLowerCase();
    const entries = history.get(key) ?? [];
    entries.push(-Number(row.amount));
    history.set(key,entries);
  }
  const medians = new Map<string,number>();
  for (const [key,entries] of history) {
    if (entries.length < 3) continue;
    entries.sort((a,b)=>a-b);
    medians.set(key, (entries[Math.floor(entries.length/2)] + entries[Math.floor((entries.length-1)/2)])/2);
  }
  for (const r of same.filter(t => t.occurred_on.startsWith(month))) {
    if (+r.amount > 0) income = income.plus(r.amount);
    if (+r.amount >= 0) continue;
    expenses = expenses.minus(r.amount);
    const key = (r.category || "Uncategorized").toLowerCase();
    categories.set(key, (categories.get(key) ?? new Decimal(0)).minus(r.amount));
    if (-Number(r.amount) > 2*(medians.get(key) ?? Infinity)) alerts.push(r);
  }
  const balances = plans.filter(p => p.currency === currency && ["asset","liability"].includes(p.kind));
  const worth = balances.length ? balances.reduce((sum,p) => p.kind === "asset" ? sum.plus(p.amount) : sum.minus(p.amount),new Decimal(0)) : null;
  const net = income.minus(expenses);
  const score = income.gt(0) && expenses.gt(0) ? Decimal.clamp(net.div(income).times(500),0,100).round().toNumber() : null;
  return {income, expenses, net, worth, score, alerts, categories:[...categories].sort((a,b)=>b[1].cmp(a[1]))};
}
