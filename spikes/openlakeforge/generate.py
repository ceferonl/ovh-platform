# SPDX-License-Identifier: MPL-2.0
"""OpenLakeForge spike (#602): write synthetic orders and order lines over the examples of the pinned source.

The other CSV files in the directory supply the ids and stay unchanged. The seed is fixed.
"""

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import polars as pl

logger = logging.getLogger("generate")

SEED = 602
LINES_PER_ORDER = 3
FIRST_DAY = "2024-02-01"
# Every date lies in the calendar dim_date, which ends on 2031-01-31.
DAYS = 730
MAX_QUANTITY = 12
# The examples sell between 1.7 and 3.8 times the cost.
MIN_MARKUP, MAX_MARKUP = 1.7, 3.8
# Gold keeps four decimals of a price and rounds amounts to two, so an amount can end on exactly half a cent.
PRICE_DECIMALS = 4
# The examples give 0 to 10 percent discount.
MAX_DISCOUNT_PERCENT = 10


def _pick(rng: np.random.Generator, table: pl.DataFrame, count: int) -> pl.DataFrame:
    """Return `count` random rows of the table."""
    return table[rng.integers(0, table.height, count)]


def orders(rng: np.random.Generator, count: int, examples: Path) -> pl.DataFrame:
    """Return the orders, each with the region of its account."""
    accounts = _pick(rng, pl.read_csv(examples / "accounts.csv"), count)
    days = np.datetime64(FIRST_DAY) + rng.integers(0, DAYS, count)
    return pl.DataFrame(
        {
            "order_id": pl.select(pl.format("O-{}", pl.int_range(1, count + 1))).to_series(),
            "customer_id": accounts["account_id"],
            "order_date": pl.Series(days).cast(pl.Date),
            "channel_id": _pick(rng, pl.read_csv(examples / "channels.csv"), count)["channel_id"],
            "promotion_id": _pick(rng, pl.read_csv(examples / "promotions.csv"), count)["promotion_id"],
            "region": accounts["region"],
            "status": pl.repeat("fulfilled", count, eager=True),
        }
    )


def order_lines(rng: np.random.Generator, count: int, order_count: int, examples: Path) -> pl.DataFrame:
    """Return the lines, three per order. The last order takes the lines that are left. Amounts can need rounding."""
    products = _pick(rng, pl.read_csv(examples / "products.csv"), count)
    order = np.minimum(np.arange(count) // LINES_PER_ORDER, order_count - 1) + 1
    quantity = rng.integers(1, MAX_QUANTITY + 1, count)
    price = np.round(products["unit_cost"].to_numpy() * rng.uniform(MIN_MARKUP, MAX_MARKUP, count), PRICE_DECIMALS)
    percent = rng.integers(0, MAX_DISCOUNT_PERCENT + 1, count)
    return pl.DataFrame({"order": order, "quantity": quantity, "unit_price": price, "percent": percent}).select(
        line_id=pl.format("OL-{}", pl.int_range(1, count + 1)),
        order_id=pl.format("O-{}", "order"),
        product_id=products["product_id"],
        quantity="quantity",
        unit_price="unit_price",
        discount_amount=(pl.col("quantity") * pl.col("unit_price") * pl.col("percent") / 100)
        .round(2)
        .cast(pl.Decimal(18, 2)),
    )


def generate(lines: int, directory: Path) -> None:
    """Write orders.csv and order_lines.csv in the directory.

    Args:
        lines: The number of order lines. The number of orders is a third of it, rounded down.
        directory: The directory with the examples.

    Raises:
        ValueError: The lines are too few for one order.
    """
    order_count = lines // LINES_PER_ORDER
    if order_count < 1:
        message = f"{lines} lines are too few for one order of {LINES_PER_ORDER} lines"
        raise ValueError(message)
    rng = np.random.default_rng(SEED)
    orders(rng, order_count, directory).write_csv(directory / "orders.csv")
    order_lines(rng, lines, order_count, directory).write_csv(
        directory / "order_lines.csv", float_precision=PRICE_DECIMALS
    )
    logger.info("RESULT generate lines=%d orders=%d", lines, order_count)


def main() -> int:
    """Generate the files from the command line."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lines", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True, help="directory with the example files")
    args = parser.parse_args()
    generate(args.lines, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
