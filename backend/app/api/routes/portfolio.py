from decimal import Decimal, InvalidOperation
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db
from app.db.models import InvestmentHolding, User
from app.services.market_data import get_ticker

router = APIRouter()


class HoldingCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, str_to_upper=True)
    symbol: str = Field(max_length=16, pattern=r"^\^?[A-Za-z0-9]+(?:[.&=-][A-Za-z0-9]+)*$")
    quantity: Decimal = Field(gt=0, max_digits=18, decimal_places=8)
    average_cost: Decimal = Field(gt=0, max_digits=18, decimal_places=4)
    currency: str = Field(default="USD", pattern=r"^[A-Za-z]{3,8}$")


class HoldingResponse(BaseModel):
    id: UUID
    symbol: str
    quantity: Decimal
    average_cost: Decimal
    currency: str


class HoldingValuation(HoldingResponse):
    last_price: Decimal | None = None
    market_value: Decimal | None = None
    cost_basis: Decimal
    unrealized_profit: Decimal | None = None
    unrealized_profit_pct: Decimal | None = None


@router.get("/holdings", response_model=list[HoldingResponse])
def list_holdings(
    current: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[InvestmentHolding]:
    return db.scalars(
        select(InvestmentHolding)
        .where(InvestmentHolding.user_id == current.id)
        .order_by(InvestmentHolding.symbol.asc())
    ).all()


@router.post("/holdings", response_model=HoldingResponse, status_code=201)
def create_holding(
    body: HoldingCreate,
    current: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> InvestmentHolding:
    symbol = body.symbol.strip().upper()
    existing = db.scalar(
        select(InvestmentHolding).where(
            InvestmentHolding.user_id == current.id,
            InvestmentHolding.symbol == symbol,
        )
    )
    if existing:
        if existing.quantity + body.quantity >= Decimal("10000000000"):
            raise HTTPException(status_code=422, detail="Combined holding quantity exceeds the supported range.")
        if existing.currency.upper() != body.currency.upper():
            raise HTTPException(
                status_code=400,
                detail=f"{symbol} already exists in {existing.currency}; use the same currency when updating it.",
            )
        total_cost = existing.quantity * existing.average_cost + body.quantity * body.average_cost
        existing.quantity += body.quantity
        existing.average_cost = total_cost / existing.quantity
        existing.currency = body.currency.upper()
        db.commit()
        db.refresh(existing)
        return existing

    holding = InvestmentHolding(
        user_id=current.id,
        symbol=symbol,
        quantity=body.quantity,
        average_cost=body.average_cost,
        currency=body.currency.upper(),
    )
    db.add(holding)
    db.commit()
    db.refresh(holding)
    return holding


@router.delete("/holdings/{symbol}", status_code=204)
def delete_holding(
    symbol: str,
    current: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    holding = db.scalar(
        select(InvestmentHolding).where(
            InvestmentHolding.user_id == current.id,
            InvestmentHolding.symbol == symbol.strip().upper(),
        )
    )
    if holding is None:
        raise HTTPException(status_code=404, detail="Holding not found.")
    db.delete(holding)
    db.commit()


@router.get("/summary", response_model=list[HoldingValuation])
def portfolio_summary(
    current: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[HoldingValuation]:
    holdings = db.scalars(
        select(InvestmentHolding)
        .where(InvestmentHolding.user_id == current.id)
        .order_by(InvestmentHolding.symbol.asc())
    ).all()
    result: list[HoldingValuation] = []
    for holding in holdings:
        cost_basis = holding.quantity * holding.average_cost
        last_price: Decimal | None = None
        try:
            ticker = get_ticker(holding.symbol)
            info = ticker.info or {}
            quote_currency = str(info.get("currency") or "").strip().upper()
            quote_symbol = str(info.get("symbol") or holding.symbol).strip().upper()
            if quote_currency == holding.currency.upper() and quote_symbol == holding.symbol.upper():
                for field in ("currentPrice", "regularMarketPrice"):
                    try:
                        price = Decimal(str(info.get(field)))
                    except InvalidOperation:
                        continue
                    if price.is_finite() and -12 <= price.adjusted() <= 14 and price > 0:
                        last_price = price
                        break
        except Exception:
            last_price = None
        market_value = holding.quantity * last_price if last_price is not None else None
        result.append(
            HoldingValuation(
                id=holding.id,
                symbol=holding.symbol,
                quantity=holding.quantity,
                average_cost=holding.average_cost,
                currency=holding.currency,
                last_price=last_price,
                market_value=market_value,
                cost_basis=cost_basis,
                unrealized_profit=market_value - cost_basis if market_value is not None else None,
                unrealized_profit_pct=((market_value - cost_basis) / cost_basis * Decimal("100")) if market_value is not None and cost_basis else None,
            )
        )
    return result
