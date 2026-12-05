-- Example 1
INSERT INTO items (name, price)
VALUES ('Laptop', 999.99)
RETURNING id;
-- <->
item = Item(name="Laptop", price=Decimal("999.99"))
session.add(item)

-- Example 2
SELECT id, name, price
FROM items
WHERE id=1;
-- <->
item = session.get(Item, 1)

-- Example 3
UPDATE items SET price=699.99
WHERE id=1
-- <->
item.price = Decimal("699.99")
session.commit()