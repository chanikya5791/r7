import { expect, it } from 'vitest';
import { env } from '../src/config';
import { newCustomer, newProduct } from '../src/helpers';
import { http } from '../src/http';

it('combines PostgreSQL preferences and MongoDB inventory without creating an order', async () => {
  const customer = await newCustomer();
  const ready = await newProduct({ stock: 5 });
  const short = await newProduct({ stock: 1 });
  const preferences = `${env.usersApi}/users/me/delivery-preferences`;
  const token = customer.token;
  const headers = { 'x-request-id': 'r7-fulfillment', 'x-shoplite-channel': 'mobile' };
  const send = (method: string, url: string, body?: unknown) => http(method, url, { token, headers, body });
  const preview = `${env.ordersApi}/orders/fulfillment-preview`;
  try {
    expect((await send('PUT', preferences, { channels: ['email', 'sms'], instructions: 'Call on arrival' })).status).toBe(200);
    const result = await send('POST', preview, {
      items: [{ productId: ready.id, quantity: 1 }, { productId: short.id, quantity: 2 }],
    });
    expect(result.status).toBe(200);
    expect(result.headers.get('x-request-id')).toBe(headers['x-request-id']);
    expect(result.headers.get('x-shoplite-channel')).toBe('mobile');
    expect(result.body).toMatchObject({ canFulfill: false, notificationChannels: ['email', 'sms'], items: [
      { productId: ready.id, available: 5, status: 'ready' },
      { productId: short.id, available: 1, status: 'shortfall' },
    ] });
    expect((await send('GET', `${env.ordersApi}/orders`)).body.total).toBe(0);
  } finally {
    expect((await send('DELETE', preferences)).status).toBe(204);
    expect((await send('GET', preferences)).body.channels).toEqual([]);
  }
});
