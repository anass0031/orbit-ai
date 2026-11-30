-- Demo operational database "shop" ingested by the ORBIT PostgreSQL connector.
-- Deterministic (setseed) and relative to CURRENT_DATE so "last month" always has data.
-- A deliberate story: Enterprise revenue in Europe drops last month because several large
-- Enterprise customers there churned (status='churned') and order volume fell.

SELECT setseed(0.42);

CREATE TABLE customers (
    customer_id   INTEGER PRIMARY KEY,
    company_name  TEXT NOT NULL,
    email         TEXT,
    segment       TEXT NOT NULL,       -- Enterprise | Mid-Market | SMB
    region        TEXT NOT NULL,       -- Europe | North America | APAC | LATAM
    country       TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active',  -- active | churned
    created_at    TIMESTAMP NOT NULL,
    updated_at    TIMESTAMP NOT NULL
);

CREATE TABLE products (
    product_id  INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    category    TEXT NOT NULL,
    unit_price  NUMERIC(10,2) NOT NULL
);

CREATE TABLE orders (
    order_id     INTEGER PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(customer_id),
    product_id   INTEGER NOT NULL REFERENCES products(product_id),
    order_date   DATE NOT NULL,
    quantity     INTEGER NOT NULL,
    amount       NUMERIC(12,2) NOT NULL,
    currency     TEXT NOT NULL DEFAULT 'USD',
    status       TEXT NOT NULL,        -- completed | refunded | pending
    updated_at   TIMESTAMP NOT NULL
);

INSERT INTO products VALUES
 (1,'Orbit Analytics Seat','Software',120.00),(2,'Orbit Storage TB','Infrastructure',45.00),
 (3,'Premium Support','Services',900.00),(4,'Data Connector Pack','Software',300.00),
 (5,'Training Workshop','Services',1500.00),(6,'Streaming Units','Infrastructure',80.00);

WITH regions AS (
  SELECT * FROM (VALUES
    ('Europe', ARRAY['France','Germany','Spain','Netherlands','Morocco']),
    ('North America', ARRAY['United States','Canada']),
    ('APAC', ARRAY['Japan','Singapore','Australia']),
    ('LATAM', ARRAY['Brazil','Mexico'])) AS r(region, countries)
)
INSERT INTO customers
SELECT g,
       'Company ' || lpad(g::text, 4, '0'),
       CASE WHEN g % 17 = 0 THEN NULL ELSE 'contact' || g || '@company' || g || '.com' END,
       CASE WHEN g % 5 = 0 THEN 'Enterprise' WHEN g % 5 IN (1,2) THEN 'Mid-Market' ELSE 'SMB' END,
       r.region,
       r.countries[1 + (g % array_length(r.countries,1))],
       'active',
       (CURRENT_DATE - INTERVAL '720 days') + (g || ' hours')::interval,
       (CURRENT_DATE - INTERVAL '720 days') + (g || ' hours')::interval
FROM generate_series(1, 400) g
JOIN regions r ON r.region = (ARRAY['Europe','North America','APAC','LATAM'])[1 + (g % 4)];

-- Enterprise customers in Europe that churn at the start of last month
UPDATE customers SET status = 'churned',
       updated_at = date_trunc('month', CURRENT_DATE) - INTERVAL '1 month' + INTERVAL '2 days'
WHERE segment = 'Enterprise' AND region = 'Europe' AND customer_id % 80 = 0;

-- ~15 months of orders
INSERT INTO orders
SELECT o,
       c.customer_id,
       1 + (o % 6),
       d.order_date,
       q.qty,
       round((p.unit_price * q.qty * CASE c.segment WHEN 'Enterprise' THEN 6 WHEN 'Mid-Market' THEN 2.5 ELSE 1 END * (0.8 + ((o * 31) % 41) / 100.0))::numeric, 2),
       'USD',
       CASE WHEN o % 41 = 0 THEN 'refunded' WHEN o % 97 = 0 THEN 'pending' ELSE 'completed' END,
       d.order_date + INTERVAL '6 hours'
FROM generate_series(1, 9000) o
-- per-row deterministic spread (an uncorrelated random() in LATERAL would be evaluated only once)
CROSS JOIN LATERAL (SELECT (CURRENT_DATE - ((o * 37) % 450))::date AS order_date) d
CROSS JOIN LATERAL (SELECT 1 + ((o * 13) % 8) AS qty) q
JOIN customers c ON c.customer_id = 1 + ((o * 7919) % 400)
JOIN products p ON p.product_id = 1 + (o % 6)
-- churned customers stop ordering after churn date
WHERE NOT (c.status = 'churned' AND d.order_date >= c.updated_at::date);

-- Indexes used by incremental ingestion (watermark on updated_at)
CREATE INDEX ON orders(updated_at);
CREATE INDEX ON customers(updated_at);
