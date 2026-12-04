# 8 Hand-Worked Carts Where Greedy Fails

All amounts are in integer minor units (e.g., `2000` = `$20.00`). Each case has a unit-sharing, exclusivity, or threshold trap where greedy choice yields a worse total than branch-and-bound.

## Case 1: Brief Worked Example (`bxgy` vs `percent_off`)
* **Cart:** 2× Shirt (`2000` each), 1× Cap (`1000`). Raw = `5000`.
* **Rules:**
  * `R-BXGY` (`priority: 10`): Buy 2 shirts, get 1 cap free (saves `1000`).
  * `R-SHIRT40` (`priority: 5`): 40% off shirts (`4000 bp`, saves `800`/shirt = `1600`).
* **Greedy:** Picks `R-BXGY` (`1000` > `800` per-unit) → total **`4000`**.
* **Optimal:** Apply `R-SHIRT40` to both shirts, cap full price → total **`3400`** (saving `1600`).

## Case 2: Order-Threshold Trap (Item Discount vs Spend Threshold)
* **Cart:** 1× Jacket (`10000`). Raw = `10000`.
* **Rules (ungrouped):**
  * `R-JACKET20`: 20% off jacket (saves `2000`, subtotal becomes `8000`).
  * `R-SAVE30`: Order spend ≥ `9000` → `3000` off order.
* **Greedy:** Takes `R-JACKET20` (`2000` item discount), dropping subtotal to `8000 < 9000`, missing `R-SAVE30` → total **`8000`**.
* **Optimal:** Skip `R-JACKET20` (`10000 >= 9000`) and take `R-SAVE30` → total **`7000`** (saving `3000`).

## Case 3: Partial Item Downgrade to Stay Above Threshold
* **Cart:** 2× Jeans (`5000` each). Raw = `10000`.
* **Rules:**
  * `R-JEANS30`: 30% off jeans (`1500` per unit; applying to both gives `3000` saving → subtotal `7000`).
  * `R-ORDER25`: Order spend ≥ `8500` → `2500` off order.
* **Greedy:** Takes `R-JEANS30` on both units (`3000` saving, subtotal `7000 < 8500`) → total **`7000`**.
* **Optimal:** Apply `R-JEANS30` to **1 unit** (`1500` saving, subtotal `8500 >= 8500`) + `R-ORDER25` (`2500` saving) → total **`6000`** (saving `4000`).

## Case 4: Bundle vs Overlapping `bxgy` + `fixed_off`
* **Cart:** 1× Burger (`1200`), 1× Fries (`500`), 1× Drink (`400`). Raw = `2100`.
* **Rules:**
  * `R-MEAL`: Bundle (Burger + Fries + Drink) for `1600` (saves `500`).
  * `R-BURGER400`: `400` off Burger.
  * `R-SNACK`: Buy 1 Fries, get 1 Drink free (saves `400`).
* **Greedy:** Picks `R-MEAL` (`500` > `400`), consuming all 3 items → total **`1600`**.
* **Optimal:** Apply `R-BURGER400` (`400`) + `R-SNACK` (`400`) = `800` saving → total **`1300`**.

## Case 5: Two Competing Bundles Sharing a Component
* **Cart:** 1× Laptop (`50000`), 1× Mouse (`3000`), 1× Bag (`4000`). Raw = `57000`.
* **Rules:**
  * `R-B1`: Bundle (Laptop + Mouse) for `48000` (saves `5000`).
  * `R-B2`: Bundle (Laptop + Bag) for `49500` (saves `4500`).
  * `R-MOUSE50`: 50% off Mouse (`1500`).
* **Greedy:** Picks `R-B1` (`5000` > `4500`) → Mouse is consumed, Bag full price → saving `5000` → total **`52000`**.
* **Optimal:** Pick `R-B2` (`4500`) + `R-MOUSE50` (`1500`) → saving `6000` → total **`51000`**.

## Case 6: `bxgy` Consuming High-Value Unit Needed by `fixed_off`
* **Cart:** 2× Coffee (`600` each), 1× Pastry (`400`). Raw = `1600`.
* **Rules:**
  * `R-B2G1`: Buy 2 Coffees, get 1 Pastry free (saves `400`).
  * `R-COFFEE250`: `250` fixed off per Coffee (`500` total).
* **Greedy:** Picks `R-B2G1` (`400` > `250` single-unit saving) → total **`1200`**.
* **Optimal:** Apply `R-COFFEE250` to both Coffees (`500` saving) → total **`1100`**.

## Case 7: Exclusivity Group Cascade (Group Choice Unlocks Multi-Unit)
* **Cart:** 1× Shirt (`3000`), 1× Tie (`1500`). Raw = `4500`.
* **Rules:**
  * `R-G1-A` (`group: "g1"`): Bundle (Shirt + Tie) for `3600` (saves `900`).
  * `R-G1-B` (`group: "g1"`): 25% off Shirt (saves `750`).
  * `R-TIE600` (`group: null`): `600` off Tie.
* **Greedy:** Picks `R-G1-A` (`900` > `750`) → Tie consumed → total **`3600`**.
* **Optimal:** Pick `R-G1-B` (`750`) + `R-TIE600` (`600`) → saving `1350` → total **`3150`**.

## Case 8: `bxgy` Same-Category Mixed Prices (`get <= buy` Rule)
* **Cart:** 2× Shirt-A (`3000` each), 2× Shirt-B (`1000` each). Raw = `8000`.
* **Rules:**
  * `R-SHIRT-B2G1`: Buy 2 shirts (`shirts`), get 1 shirt (`shirts`) free (with `price(get) <= min_price(buy)`).
  * `R-A25`: 25% off Shirt-A (`750` each).
* **Greedy (`bxgy` picks highest-priced buy units first):** Picks `R-SHIRT-B2G1` (`1000` > `750`), consuming `A, A` as `buy` and `B` as `get` (`1000` saving), leaving only `1×B` (not eligible for `R-A25`) → total **`7000`**.
* **Optimal:** Apply `R-SHIRT-B2G1` to `(A, B, B)` (`B` free = `1000` saving), leaving `1×A` for `R-A25` (`750` saving) → total saving `1750` → total **`6250`**.
