-- Synthetic orders. Each statement occupies one line.
BEGIN;
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, amount REAL, status TEXT);
INSERT INTO customers VALUES (1, 'Ana'), (2, 'Luis'), (3, 'Sofia');
INSERT INTO orders VALUES (101, 1, 75.50, 'paid'), (102, 2, 180, 'pending'), (103, 1, 260, 'paid'), (104, 3, 120, 'paid');
CREATE INDEX by_status ON orders(status);
COMMIT;
EXPLAIN SELECT name, amount FROM orders JOIN customers ON orders.customer_id = customers.id WHERE status = 'paid' ORDER BY amount DESC LIMIT 2;
SELECT name, amount FROM orders JOIN customers ON orders.customer_id = customers.id WHERE status = 'paid' ORDER BY amount DESC LIMIT 2;
