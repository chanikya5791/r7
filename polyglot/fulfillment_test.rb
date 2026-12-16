require 'json'
require 'minitest/autorun'
require 'net/http'
require 'securerandom'

class FulfillmentTest < Minitest::Test
  def call(port, method, path, body = nil, customer = 'unused', request_id = 'ruby-fixture')
    uri = URI("http://127.0.0.1:#{port}#{path}")
    request = Net::HTTP.const_get(method).new(uri)
    request['X-Customer-Id'] = customer
    request['X-Request-Id'] = request_id
    request['Content-Type'] = 'application/json'
    request.body = JSON.generate(body) if body
    response = Net::HTTP.start(uri.host, uri.port, open_timeout: 3, read_timeout: 5) { |http| http.request(request) }
    [response.code.to_i, response.body ? JSON.parse(response.body) : nil, response]
  end

  def test_br101_preview_joins_delivery_preferences_and_inventory
    customer = "api-#{SecureRandom.hex(4)}"
    path = "/profiles/#{customer}"
    assert_equal 200, call(18106, 'Put', path, { channels: %w[email sms] }).first
    status, result, response = call(18102, 'Post', '/orders/preview',
      { items: [{ sku: 'BOOK', quantity: 2 }, { sku: 'PEN', quantity: 1 }] }, customer)
    assert_equal 200, status
    assert_equal %w[email sms], result['channels']
    assert_equal %w[BOOK PEN], result['items'].map { |line| line['sku'] }
    assert_equal 'ruby-fixture', response['X-Request-Id']
  ensure
    assert_equal 204, call(18106, 'Delete', path).first
  end

  def test_br102_worker_reserves_stock_and_persists_final_status
    sku = "TEST-#{SecureRandom.hex(4).upcase}"
    assert_equal 200, call(18103, 'Patch', "/inventory/#{sku}", { available: 5 }).first
    items = { items: [{ sku: sku, quantity: 2 }] }
    status, created = call(18102, 'Post', '/orders', items, 'ruby')
    assert_equal 201, status
    deadline = Process.clock_gettime(Process::CLOCK_MONOTONIC) + 10
    loop do
      _, order = call(18102, 'Get', "/orders/#{created['id']}", nil, 'ruby')
      break if order['status'] == 'FULFILLED'
      flunk "Order remained #{order['status']}" if Process.clock_gettime(Process::CLOCK_MONOTONIC) >= deadline
      sleep 0.1
    end
    assert_equal 3, call(18103, 'Get', '/inventory')[1][sku]
    assert_equal 200, call(18103, 'Put', "/reservations/#{created['id']}", items).first
    assert_equal 3, call(18103, 'Get', '/inventory')[1][sku]
    assert_equal 404, call(18102, 'Get', "/orders/#{created['id']}", nil, 'other').first
  end
end
