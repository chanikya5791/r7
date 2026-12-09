import { describe, expect, it } from 'vitest';
import { env } from '../src/config';
import { expectError, newCustomer, newProduct, placeOrder, waitForStatus } from '../src/helpers';
import { get, post } from '../src/http';

const orders = env.ordersApi;

describe('cross-service checkout and order context', () => {
  it('quotes the current catalog price and Users identity without persisting an order', async () => {
    const product = await newProduct({ stock: 5, priceCents: 1715 });
    const customerName = "Lineage Customer";
    const customer = await newCustomer(customerName);
    const before = await get(`${orders}/orders`, { token: customer.token });
    const result = await post(`${orders}/orders/quote`, { token: customer.token, body: { items: [{ productId: product.id, quantity: 2 }] } });
    expect(result.status).toBe(200);
    expect(result.body).toMatchObject({ customerName, totalCents: 3430, items: [{ productId: product.id, unitPriceCents: 1715, lineTotalCents: 3430 }] });
    const after = await get(`${orders}/orders`, { token: customer.token });
    expect(after.body.total).toBe(before.body.total);
  });

  it('rejects unavailable stock and names the shortfall without creating an order', async () => {
    const product = await newProduct({ stock: 1 });
    const customer = await newCustomer();
    const result = await post(`${orders}/orders/quote`, { token: customer.token, body: { items: [{ productId: product.id, quantity: 2 }] } });
    expect(result.status).toBe(409);
    expect(result.body.error).toMatchObject({ code: 'INSUFFICIENT_STOCK', details: { items: [{ productId: product.id, requested: 2, available: 1 }] } });
    const list = await get(`${orders}/orders`, { token: customer.token });
    expect(list.body.total).toBe(0);
  });

  it('combines persisted order, Users identity, MongoDB stock and Kafka-driven activity', async () => {
    const product = await newProduct({ stock: 6 });
    const customerName = "Lineage Customer";
    const customer = await newCustomer(customerName);
    const stranger = await newCustomer();
    const placed = await placeOrder(customer, [{ productId: product.id, quantity: 2 }]);
    expect(placed.status).toBe(201);
    const id = placed.body.id;
    await waitForStatus(customer, id, ['PROCESSED']);
    const result = await get(`${orders}/orders/${id}/context`, { token: customer.token });
    expect(result.status).toBe(200);
    expect(result.body).toMatchObject({ order: { id, status: 'PROCESSED' }, customerName, stock: { productId: product.id, stock: 4 } });
    expect(result.body.activity.map((event: { type: string }) => event.type)).toEqual(expect.arrayContaining(['ORDER_RECEIVED', 'STOCK_RESERVED']));
    expectError(await get(`${orders}/orders/${id}/context`, { token: stranger.token }), 403, 'FORBIDDEN');
  });
});
