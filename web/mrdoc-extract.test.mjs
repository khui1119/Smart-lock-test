import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('./mrdoc-extract.js', import.meta.url), 'utf8');
function element(tag, children = [], classes = []) {
  const node = {
    nodeType: 1, tagName: tag.toUpperCase(),
    childNodes: children.map(c => typeof c === 'string' ? { nodeType: 3, textContent: c } : c),
    classList: { contains: c => classes.includes(c) },
    getAttribute(name) { return name === 'href' ? this.href || null : null; },
    get children() { return this.childNodes.filter(c => c.nodeType === 1); },
    get textContent() { return this.childNodes.map(c => c.textContent).join(''); },
    querySelectorAll(selector) {
      return this.children.flatMap(c => [...(c.tagName === selector.toUpperCase() || selector === 'a[href]' && c.tagName === 'A' && c.href ? [c] : []), ...c.querySelectorAll(selector)]);
    },
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; },
  };
  return node;
}
function extract(root) {
  return runInNewContext(script, {
    document: { title: 'MQTT', querySelector: selector => selector === '#content.markdown-body' ? root : element('h1', ['MQTT 文档']) },
    location: { href: 'https://wiki.test/doc/1/#section', origin: 'https://wiki.test' }, URL,
  });
}

test('read only正文 keeps JSON and table structure and ignores page controls', () => {
  const root = element('div', [
    element('h2', ['查询配置', element('a', ['icon'], ['anchor'])]),
    element('pre', [element('button', ['复制']), element('code', ['{\n  "cmd": "getConfig"\n}'])]),
    element('table', [
      element('tr', [element('th', ['code']), element('th', ['含义'])]),
      element('tr', [element('td', ['000000']), element('td', ['成功|通过'])]),
    ]),
    element('input', ['secret']), element('script', ['do not copy']),
  ]);
  const result = extract(root);
  assert.match(result.documentText, /## 查询配置/);
  assert.match(result.documentText, /```json\n\{\n  "cmd": "getConfig"\n\}\n```/);
  assert.match(result.documentText, /\| 000000 \| 成功\\\|通过 \|/);
  assert.doesNotMatch(result.documentText, /复制|secret|do not copy|icon/);
  assert.equal(result.sourceReference, 'https://wiki.test/doc/1/');
});

test('preserves document links and follows only explicit same-origin configuration documents', () => {
  const link = (label, href) => Object.assign(element('a', [label]), {href});
  const result = extract(element('div', [
    link('设备配置项文档', 'https://wiki.test/doc/2/'),
    link('设备配置项文档', 'https://wiki.test/doc/2/'),
    link('配置说明', 'https://other.test/doc/3/'),
    link('配置说明', 'https://wiki.test/doc/4/?token=x'),
    link('删除配置文档', 'https://wiki.test/delete/5/'),
    link('人员接口', 'https://wiki.test/doc/6/'),
  ]));
  assert.deepEqual([...result.configurationLinks], ['https://wiki.test/doc/2/']);
  assert.match(result.documentText, /\[设备配置项文档\]\(https:\/\/wiki.test\/doc\/2\/\)/);
});
test('login and error pages never become protocol content', () => {
  assert.match(extract(null).error, /未找到协议正文/);
  assert.match(extract(element('div')).error, /未找到协议正文/);
});


test('layout table messages retain JSON lines and request/reply labels', () => {
  const root = element('div', [element('h2', ['指令查询']), element('table', [
    element('tr', [element('td', ['请求示例']), element('td', [element('p', ['{']), element('p', ['"x":1']), element('p', ['}'])])]),
    element('tr', [element('td', ['返回示例']), element('td', [element('pre', [element('code', ['{\n"code":"OK"\n}'])])])]),
  ])]);
  const result = extract(root);
  assert.match(result.documentText, /请求示例[\s\S]*\{\n+"x":1\n+\}/);
  assert.match(result.documentText, /返回示例[\s\S]*```json\n\{\n"code":"OK"\n\}\n```/);
});
