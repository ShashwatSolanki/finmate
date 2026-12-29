import { describe, it, expect } from "vitest";
import { summary, health, budgetSpend, nextBill, goalDate, type Tx, type Plan } from "./finance";

const row = (amount:string, date="2026-06-10", currency="INR"):Tx =>
  ({id:"id", category:"Food", description:"Lunch", occurred_on:date, currency, amount});
const target:Plan = {kind:"goal", name:"Trip", id:"g", amount:"200", saved:"99.99", monthly:"100", currency:"INR", due_date:null};

describe("Financial calculations",()=>{
  it("keeps currencies separate and avoids counting goals as balances",()=>{
    const result=summary([row("-0.10"),row("-0.20"),row("10"),row("100","2026-06-10","USD")],[target],"INR","2026-06");
    expect(result.net.toString()).toBe("9.7");
    expect(result.score).toBe(100);
    expect(result.worth).toBeNull();
    expect(summary([],[],"INR","2026-06").score).toBeNull();
  });
  it("requires three historical expenses before flagging an outlier",()=>{
    const earlier=[row("-10","2026-05-01"),row("-12","2026-05-02")];
    expect(summary([...earlier,row("-50")],[],"INR","2026-06").alerts).toHaveLength(0);
    expect(summary([...earlier,row("-25","2026-05-05"),row("-25")],[],"INR","2026-06").alerts).toHaveLength(1);
  });
  it("uses inclusive budget dates, exact categories and only matching debits",()=>{
    expect(budgetSpend({id:"b",category:"food",currency:"INR",period_start:"2026-06-01",period_end:"2026-06-10",limit_amount:"30"},
      [row("-10"),row("15"),row("-2","2026-05-20"),row("-6","2026-06-01","USD"),{...row("-25"),category:"Fast food"}]).toNumber()).toBe(10);
  });
  it("clamps bill dates and rounds goal months up",()=>{
    expect(nextBill("2024-01-31","2024-02-03","quarterly")).toBe("2024-04-30");
    expect(nextBill("2024-02-29","2025-01-01","yearly")).toBe("2025-02-28");
    expect(nextBill("2024-03-01","2024-03-10","weekly")).toBe("2024-03-15");
    expect(nextBill("2024-01-31","2024-02-03")).toBe("2024-02-29");
    expect(nextBill("2024-01-31","2024-03-01")).toBe("2024-03-31");
    expect(goalDate(target,"2026-12-31")).toContain("2027-02-28");
  });
  it("compares category totals by currency and scores matching monthly limits",()=>{
    const rows = [row("100"),row("-75"),row("-50","2026-05-12"),row("-130","2026-05-10","USD")];
    const data = summary(rows,[],"INR","2026-06");
    expect(data.increases[0].percent.toNumber()).toBe(50);
    const budget = {id:"b",category:"food",currency:"INR",period_start:"2026-06-01",period_end:"2026-06-30",limit_amount:"70"};
    expect(health(data,[budget,{...budget,currency:"USD"}],rows,"INR","2026-06")).toEqual({score:70,within:0,count:1,budgetScore:0});
    expect(health(data,[],rows,"INR","2026-06")?.score).toBe(100);
  });
});
