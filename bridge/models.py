"""Request model for the TradingView webhook."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, SecretStr, field_validator, model_validator


class Alert(BaseModel):
    """A validated TradingView alert.

    ``strategy.order.action`` in Pine Script yields lowercase ``buy``/``sell``,
    so ``action`` is upper-cased before validation. ``EXIT`` has no quantity:
    it always closes the whole position in that symbol.
    """

    secret: SecretStr
    alert_id: str | None = Field(default=None, max_length=128)
    symbol: str = Field(min_length=1, max_length=64)
    action: Literal["BUY", "SELL", "EXIT"]
    qty: int | None = Field(default=None, gt=0)
    price: float = Field(gt=0)
    strategy: str = Field(default="", max_length=64)

    @field_validator("action", mode="before")
    @classmethod
    def _upper_action(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    @field_validator("symbol")
    @classmethod
    def _clean_symbol(cls, value: str) -> str:
        return value.strip().upper()

    @model_validator(mode="after")
    def _qty_required_for_entries(self) -> Alert:
        if self.action in ("BUY", "SELL") and self.qty is None:
            raise ValueError("qty is required for BUY and SELL")
        return self

    def public_dict(self) -> dict[str, object]:
        """Payload without the secret, safe to log."""
        return self.model_dump(exclude={"secret"})
