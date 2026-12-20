"""Shared, storage-safe carton parameters (cm, kg and m³)."""
from decimal import Decimal, ROUND_HALF_UP

from pydantic import BaseModel, Field


class CartonParameters(BaseModel):
    outer_capacity: Decimal = Field(default=Decimal(0), ge=0, lt=100000000, decimal_places=4)
    outer_gross_weight: Decimal = Field(default=Decimal(0), ge=0, lt=100000000, decimal_places=4)
    outer_net_weight: Decimal = Field(default=Decimal(0), ge=0, lt=100000000, decimal_places=4)
    outer_length: Decimal = Field(default=Decimal(0), ge=0, lt=100000000, decimal_places=4)
    outer_width: Decimal = Field(default=Decimal(0), ge=0, lt=100000000, decimal_places=4)
    outer_height: Decimal = Field(default=Decimal(0), ge=0, lt=100000000, decimal_places=4)
    outer_volume: Decimal = Field(default=Decimal(0), ge=0, lt=1000000, decimal_places=6)

    def normalized(self) -> "CartonParameters":
        values = self.model_dump()
        if self.outer_capacity <= 0:
            raise ValueError("外箱装量必须大于 0")
        if all(values[key] > 0 for key in ("outer_length", "outer_width", "outer_height")):
            values["outer_volume"] = (self.outer_length * self.outer_width * self.outer_height / Decimal(1000000)).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_UP)
        return CartonParameters.model_validate(values)
