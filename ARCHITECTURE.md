# Architecture

## ETA formula

eta_minutes = prep_minutes_of_the_slowest_dish + travel_minutes, where travel_minutes = haversine_km(restaurant, user) / 20 km/h * 60, rounded up.

## Order lifecycle

```
PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
   \          \
    +----------+--> CANCELLED
```

Every transition writes an `order_events` row. `POST /api/dev/tick/{order_id}` (dev only)
moves an order one step forward.
