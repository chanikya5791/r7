require 'json'
require 'net/http'
require 'minitest/autorun'

class RequirementsGraphTest < Minitest::Test
  SOURCE = 'shoplite-polyglot-requirements.md'
  REQUIREMENTS = {
    'REQ-101' => 'POST /orders/preview',
    'REQ-102' => 'POST /orders',
    'REQ-103' => 'PUT /profiles/{id}'
  }.freeze

  def api(method, path, body = nil, expected = 200)
    uri = URI((ENV['CANARYQA_URL'] || 'http://127.0.0.1:4000') + '/api' + path)
    request = Net::HTTP.const_get(method).new(uri)
    request['Content-Type'] = 'application/json'
    request['Authorization'] = "Bearer #{@token}" if @token
    request.body = JSON.generate(body) if body
    response = Net::HTTP.start(uri.host, uri.port, open_timeout: 5, read_timeout: 120) { |http| http.request(request) }
    assert_equal expected, response.code.to_i, "#{method} #{path} returned HTTP #{response.code}"
    JSON.parse(response.body)
  end

  def test_document_ingest_creates_requirements_criteria_and_api_edges_idempotently
    @token = ENV['CANARYQA_TOKEN'] || api('Post', '/auth/login', {
      email: ENV.fetch('CANARYQA_EMAIL'), secret: ENV.fetch('CANARYQA_LOGIN_SECRET')
    }).fetch('token')
    folder = api('Post', '/catalog/folders/ensure', {
      label: ENV.fetch('CANARYQA_PRODUCT', 'ShopLite Polyglot'), nodeType: 'product', storage: 'database'
    }).fetch('folder')
    base = "/knowledge/products/#{folder.fetch('id')}"
    source = File.read(ENV.fetch('SHOPLITE_REQUIREMENTS', File.expand_path('../../r5/polyglot/requirements.md', __dir__)))
    payload = { sources: ['document'], documents: [{ name: SOURCE, text: source }], useModel: false, wait: true }
    ids = {}

    2.times do
      report = api('Post', "#{base}/ingest", payload).fetch('report')
      refute report.fetch('modelUsed')
      requirements = api('Get', "#{base}/entities?type=Requirement").fetch('entities')
      REQUIREMENTS.each do |id, operation|
        matches = requirements.select { |row| row.dig('attributes', 'requirementId') == id }
        assert_equal 1, matches.length, "Expected exactly one live #{id}"
        node = matches.first
        ids[id] ||= node.fetch('id')
        assert_equal ids[id], node.fetch('id')
        evidence = node.fetch('provenance').find { |prov| prov['source'] == 'document' && prov['id'] == SOURCE }
        refute_nil evidence, "Missing source evidence for #{id}"
        refute_empty evidence.fetch('span')
        refute_empty evidence.fetch('version')
        details = api('Get', "#{base}/entity?#{URI.encode_www_form(key: node.fetch('key'))}")
        edges = details.fetch('edges')
        neighbours = details.fetch('neighbours')
        assert edges.any? { |edge| edge['type'] == 'SPECIFIES' && neighbours.any? { |n| n['key'] == edge['to'] && n['type'] == 'AcceptanceCriterion' } },
          "Missing acceptance criterion for #{id}"
        normalized = operation.gsub(/\{[^}]+\}/, '*')
        assert edges.any? { |edge| edge['type'] == 'IMPLEMENTED_BY' && neighbours.any? { |n| n['key'] == edge['to'] && n['type'] == 'ApiOperation' && [operation, normalized].include?(n['name']) } },
          "Missing operation #{operation} for #{id}"
      end
      rules = api('Get', "#{base}/entities?type=BusinessRule").fetch('entities')
      assert_includes rules.map { |row| row.dig('attributes', 'ruleId') }.compact, 'BR-101'
      assert_includes rules.map { |row| row.dig('attributes', 'ruleId') }.compact, 'BR-102'
    end
    puts "Verified #{folder.fetch('id')} and #{ids.length} requirements"
  end
end
