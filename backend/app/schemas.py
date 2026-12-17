from decimal import Decimal
from pydantic import BaseModel, Field, field_validator


class LoginRequest(BaseModel):
    role: str = Field(pattern="^(PLAYER|DMAT|ADMIN)$")
    identifier: str = Field(min_length=1)
    password: str = Field(min_length=1)
    device_identifier: str | None = None


class CreateNamedUser(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=6, max_length=256)


class PatchUser(BaseModel):
    name: str | None = None
    status: str | None = Field(default=None, pattern="^(ACTIVE|INACTIVE|FROZEN)$")


class ResetPassword(BaseModel):
    new_password: str = Field(min_length=6, max_length=256)
    reauth_token: str


class StockIn(BaseModel):
    symbol: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=255)
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|INACTIVE)$")


class TransactionIn(BaseModel):
    buyer_id: str = Field(min_length=1)
    seller_id: str = Field(min_length=1)
    stock_id: int
    quantity: int
    execution_price: Decimal
    idempotency_key: str | None = None


class ValidateIn(BaseModel):
    buyer_id: str = Field(min_length=1)
    seller_id: str = Field(min_length=1)
    stock_id: int
    quantity: int
    execution_price: Decimal


class ReauthIn(BaseModel):
    email: str = Field(min_length=3)
    password: str = Field(min_length=1)
    scope: str = Field(min_length=1, max_length=255)


class CashAdjustment(BaseModel):
    player_id: int
    reauth_token: str
    reason: str = Field(min_length=3)
    new_total_cash: Decimal | None = None
    delta: Decimal | None = None


class HoldingAdjustment(BaseModel):
    player_id: int
    stock_id: int
    reauth_token: str
    reason: str = Field(min_length=3)
    new_total_quantity: int | None = None
    delta: int | None = None


class LtpAdjustment(BaseModel):
    stock_id: int
    reauth_token: str
    reason: str = Field(min_length=3)
    new_ltp: Decimal


class SensitiveOp(BaseModel):
    reauth_token: str
    reason: str | None = None
