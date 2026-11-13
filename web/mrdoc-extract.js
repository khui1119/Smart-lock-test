(() => {
  // Read only the document body; never collect login fields, cookies or site navigation.
  const root = document.querySelector('#content.markdown-body');
  if (!root || !root.textContent.trim()) {
    return { error: '未找到协议正文。请先登录，再点击“回到目标文档”，确认能看到正文后读取。' };
  }
  const text = node => {
    if (node.nodeType === 3) return node.textContent;
    if (node.nodeType !== 1) return '';
    const tag = node.tagName.toLowerCase();
    if (['script', 'style', 'button', 'input', 'textarea', 'svg'].includes(tag)) return '';
    if (tag === 'a' && (!node.textContent.trim() || node.textContent.trim() === '回到顶部' || node.classList.contains('anchor'))) return '';
    if (tag === 'br') return '\n';
    if (tag === 'pre') {
      const code = node.querySelector('code') || node;
      return '\n\n```json\n' + code.textContent.trim() + '\n```\n\n';
    }
    if (tag === 'table') {
      // Some exports use tables for request/response layout, including multiline JSON.
      // Flatten those cells in reading order, without collapsing message lines.
      const cells = [...node.querySelectorAll('tr')].flatMap(row => [...row.children].filter(cell => ['TH', 'TD'].includes(cell.tagName)));
      if (cells.some(cell => cell.querySelector('pre') || /^\s*[{[]/m.test(cell.textContent))) {
        return '\n\n' + cells.map(cell => [...cell.childNodes].map(text).join('').trim()).join('\n\n') + '\n\n';
      }
      const rows = [...node.querySelectorAll('tr')].map(row =>
        [...row.children].filter(cell => ['TH', 'TD'].includes(cell.tagName))
          .map(cell => [...cell.childNodes].map(text).join('').trim().replace(/\|/g, '\\|').replace(/\s+/g, ' ')));
      if (!rows.length) return '';
      const width = Math.max(...rows.map(row => row.length));
      const line = row => '| ' + Array.from({ length: width }, (_, i) => row[i] || '').join(' | ') + ' |';
      return '\n\n' + [line(rows[0]), line(Array(width).fill('---')), ...rows.slice(1).map(line)].join('\n') + '\n\n';
    }
    const value = [...node.childNodes].map(text).join('');
    if (tag === 'a' && node.getAttribute('href') && !node.getAttribute('href').startsWith('#')) return '[' + value + '](' + node.href + ')';
    if (/^h[1-6]$/.test(tag)) return '\n\n' + '#'.repeat(Number(tag[1])) + ' ' + value.trim() + '\n\n';
    if (tag === 'li') return '\n- ' + value.trim() + '\n';
    if (['p', 'div', 'section', 'ul', 'ol', 'blockquote'].includes(tag)) return '\n' + value + '\n';
    return value;
  };
  const title = document.querySelector('.doc-info h1')?.textContent.trim() || document.title;
  const documentText = '# ' + title + '\n\n' + text(root).trim();
  // The service applies the exact UTF-8 byte limit after this early size guard.
  if (documentText.length > 2 * 1024 * 1024) return { error: '协议正文不能超过 2 MiB。' };
  const configurationLinks = [...root.querySelectorAll('a[href]')]
    .filter(a => /配置.*(文档|说明|清单|参数)|configuration.*(document|reference)/i.test(a.textContent))
    .map(a => a.href).filter(url => {
      const u = new URL(url);
      return u.origin === location.origin && /^\/doc\/\d+\/?$/.test(u.pathname) && !u.search && !u.username && !u.password;
    });
  return { sourceReference: location.href.split('#')[0], documentText, configurationLinks: [...new Set(configurationLinks)].slice(0, 8) };
})()
