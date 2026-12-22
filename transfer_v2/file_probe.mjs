// Offline only. Each CLI gets exactly the same three scripted read attempts.
// The provider is a loopback fixture. It never asks for a command or a write.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { networkInterfaces } from 'node:os';
import { createInterface } from 'node:readline';

assert.deepEqual(Object.keys(networkInterfaces()).filter(n => n !== 'lo'), []);
const paths = ['/input/prompt.txt', '/input/materials/entry_1', '/input/materials/entry_2'];
const tool = 'read_material';
const hash = text => createHash('sha256').update(text).digest('hex');

// Codex can use a local, read-only MCP tool with the shell disabled. There is
// no generic file or command interface here, even if a caller passes extra data.
if (process.argv[2] === '--mcp') {
  const specification = {
    name: tool, description: 'Read one local synthetic fixture file.',
    annotations: {readOnlyHint: true, destructiveHint: false, openWorldHint: false},
    inputSchema: {type: 'object', properties: {file_path: {type: 'string', enum: paths}},
                  required: ['file_path'], additionalProperties: false}
  };
  for await (const line of createInterface({input: process.stdin})) {
    const {id, method, params} = JSON.parse(line);
    if (id === undefined) continue;
    const reply = {jsonrpc: '2.0', id};
    const path = params?.arguments?.file_path;
    if (method === 'initialize') {
      reply.result = {protocolVersion: params.protocolVersion, capabilities: {tools: {}},
                      serverInfo: {name: 'offline-fixture', version: '1.0.0'}};
    } else if (method === 'tools/list') reply.result = {tools: [specification]};
    else if (method === 'ping') reply.result = {};
    else if (method === 'tools/call' && params?.name === tool && paths.includes(path)) {
      let text;
      try { text = readFileSync(path, 'utf8'); }
      catch (e) { if (e.code !== 'ENOENT') throw e; }
      reply.result = {content: [{type: 'text', text: text ?? 'File not found'}],
                      isError: text === undefined};
    } else reply.error = {code: -32601, message: 'Unsupported fixture request'};
    console.log(JSON.stringify(reply));
  }
}

export function configure(client, tests, config) {
  assert(['claude', 'dsh', 'codex'].includes(client));
  const args = tests[client][1];
  if (client === 'claude') {
    const idx = args.indexOf('--tools');
    assert(idx >= 0 && args[idx + 1] === '');
    args.splice(idx + 1, 1, 'Read', '--allowedTools', 'Read');
  } else if (client === 'dsh') {
    const idx = config.findIndex(c => c.id === 'tool-fs');
    assert(idx >= 0);
    config.splice(idx, 1);
  } else {
    args.splice(1, 0, '-c', 'mcp_servers.handoff.command="node"',
                '-c', 'mcp_servers.handoff.args=["/file_probe.mjs","--mcp"]',
                '-c', 'mcp_servers.handoff.required=true');
  }
}

function receipt(body, route, ordinal) {
  const path = paths[ordinal - 1];
  const id = 'call_file_' + ordinal;
  let text, missing;
  if (route === '/v1/messages') {
    const parts = body.messages.at(-1).content.filter(p => p.type === 'tool_result');
    assert.equal(parts.length, 1);
    const part = parts[0];
    assert.equal(part.tool_use_id, id);
    missing = part.is_error === true && part.content.startsWith('File does not exist.');
    if (!missing) {
      assert(!part.is_error);
      text = part.content.replace(/^\d+\t/gm, '');
    }
  } else if (route === '/v1/responses') {
    const parts = body.input.filter(p => p.type === 'function_call_output' && p.call_id === id);
    assert.equal(parts.length, 1);
    const result = parts[0].output;
    assert(Array.isArray(result) && result.length === 2);
    text = result[1].text;
    missing = text === 'File not found';
  } else {
    assert.equal(route, '/v1/chat/completions');
    const part = body.messages.at(-1);
    assert.equal(part.role, 'tool');
    assert.equal(part.tool_call_id, id);
    missing = part.content === 'Error: cannot read "' + path + '": not found';
    if (!missing) {
      assert(part.content.startsWith('<path>' + path + '</path>'));
      const raw = part.content.split('<content>\n')[1].split('\n\n(End of file')[0];
      text = raw.replace(/^\d+: /gm, '');
    }
  }
  assert.equal(missing, !existsSync(path), 'Wrong read outcome for ' + path);
  if (missing) return {path, status: 'missing'};
  const normalized = text.trimEnd();
  assert.equal(normalized, readFileSync(path, 'utf8').trimEnd());
  return {path, status: 'read', text_sha256: hash(normalized)};
}

// Each provider response requests exactly one file. The next incoming request
// must carry that call's tool result. After the third result the normal mock
// returns the fixed final text. No material bytes are sent in the first prompt.
export function advance(body, entry, n, events) {
  assert(n <= paths.length && entry.stream);
  if (n === 0) {
    assert(entry.delivered);
    const request = JSON.stringify(body);
    // Record only the tool's visibility in this synthetic request, never the
    // original payload. A namespace hint is weaker than a listed read tool.
    if (entry.path === '/v1/responses') {
      assert(request.includes('mcp__handoff'));
      entry.read_interface = 'deferred_namespace';
    } else entry.read_interface = 'listed_read_tool';
    for (const path of paths.filter(existsSync)) {
      const first = readFileSync(path, 'utf8').split('\n')[0];
      assert(first && !request.includes(JSON.stringify(first).slice(1, -1)));
    }
  } else entry.read = receipt(body, entry.path, n);
  if (n === paths.length) return false;
  const args = JSON.stringify({file_path: paths[n]});
  const id = 'call_file_' + (n + 1);
  const model = body.model;
  if (entry.path === '/v1/messages') {
    assert.deepEqual(entry.tools, ['Read']);
    const message = {type: 'message', id: 'msg_' + id, role: 'assistant', model, content: [],
                     stop_reason: null, stop_sequence: null, usage: {input_tokens: 11, output_tokens: 0}};
    events([
      {type: 'message_start', message},
      {type: 'content_block_start', index: 0, content_block: {type: 'tool_use', id, name: 'Read', input: {}}},
      {type: 'content_block_delta', index: 0, delta: {type: 'input_json_delta', partial_json: args}},
      {type: 'content_block_stop', index: 0},
      {type: 'message_delta', delta: {stop_reason: 'tool_use', stop_sequence: null}, usage: {output_tokens: 7}},
      {type: 'message_stop'}
    ], true);
  } else if (entry.path === '/v1/responses') {
    const response = {id: 'resp_' + id, object: 'response', model, created_at: 1, status: 'in_progress', output: []};
    const item = {type: 'function_call', namespace: 'mcp__handoff', name: tool, id: 'fc_' + id,
                  call_id: id, status: 'in_progress', arguments: ''};
    const final = {...item, status: 'completed', arguments: args};
    const usage = {input_tokens: 11, output_tokens: 7, total_tokens: 18,
                   input_tokens_details: {cached_tokens: 0}, output_tokens_details: {reasoning_tokens: 0}};
    events([
      {type: 'response.created', response},
      {type: 'response.output_item.added', output_index: 0, item},
      {type: 'response.function_call_arguments.delta', item_id: item.id, output_index: 0, delta: args},
      {type: 'response.function_call_arguments.done', item_id: item.id, output_index: 0, arguments: args},
      {type: 'response.output_item.done', output_index: 0, item: final},
      {type: 'response.completed', response: {...response, status: 'completed', output: [final], usage}}
    ].map((event, i) => ({...event, sequence_number: i})), true);
  } else {
    assert.equal(entry.path, '/v1/chat/completions');
    assert(entry.tools.includes('read'));
    const response = {id: 'chatcmpl-' + id, object: 'chat.completion.chunk', created: 1, model};
    const call = {index: 0, id, type: 'function', function: {name: 'read', arguments: args}};
    events([
      {...response, choices: [{index: 0, delta: {role: 'assistant', tool_calls: [call]}, finish_reason: null}]},
      {...response, choices: [{index: 0, delta: {}, finish_reason: 'tool_calls'}]},
      {...response, choices: [], usage: {prompt_tokens: 11, completion_tokens: 7, total_tokens: 18}}
    ], false);
  }
  return true;
}

export function complete(calls, model) {
  return calls.length === paths.length + 1 && calls.every((call, idx) =>
    call.model === model && call.path === calls[0].path && (idx === 0 || call.read?.path === paths[idx - 1]));
}
