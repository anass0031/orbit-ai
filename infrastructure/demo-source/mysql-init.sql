-- Optional MySQL demo source ("inventory"), started with: docker compose --profile extras up -d mysql-source
CREATE TABLE warehouses (
  warehouse_id INT PRIMARY KEY,
  name VARCHAR(80) NOT NULL,
  region VARCHAR(40) NOT NULL
);
CREATE TABLE stock_levels (
  id INT PRIMARY KEY AUTO_INCREMENT,
  warehouse_id INT NOT NULL,
  product_id INT NOT NULL,
  quantity INT NOT NULL,
  updated_at DATETIME NOT NULL
);
INSERT INTO warehouses VALUES (1,'Paris DC','Europe'),(2,'Rotterdam Hub','Europe'),(3,'Dallas DC','North America'),(4,'Singapore Hub','APAC');
INSERT INTO stock_levels (warehouse_id, product_id, quantity, updated_at)
SELECT 1 + (n % 4), 1 + (n % 6), 50 + ((n * 37) % 900), NOW() - INTERVAL (n % 90) DAY
FROM (SELECT a.N + b.N * 10 + c.N * 100 AS n FROM
      (SELECT 0 AS N UNION SELECT 1 UNION SELECT 2 UNION SELECT 3 UNION SELECT 4 UNION SELECT 5 UNION SELECT 6 UNION SELECT 7 UNION SELECT 8 UNION SELECT 9) a,
      (SELECT 0 AS N UNION SELECT 1 UNION SELECT 2 UNION SELECT 3 UNION SELECT 4 UNION SELECT 5 UNION SELECT 6 UNION SELECT 7 UNION SELECT 8 UNION SELECT 9) b,
      (SELECT 0 AS N UNION SELECT 1 UNION SELECT 2 UNION SELECT 3 UNION SELECT 4) c) nums;
