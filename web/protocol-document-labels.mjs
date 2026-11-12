// Display document headings while retaining original source coordinates in saved evidence.
export function documentHeading(value) {
  return String(value || '').replace(/^\s*(?:第[一二三四五六七八九十百零〇两0-9]+[章节篇部]\s*|[一二三四五六七八九十百零〇两]+[、.．：:]\s*|\d+(?:\.\d+)*(?:[、.．：:]\s*|\s+))/, '').trim();
}

export function documentLocation(feature, source = '') {
  if (!feature) {
    const text = String(source).replace(/(?:第\s*)?行\s*\d+|第\s*\d+\s*行/g, '').trim();
    return /^\d*$/.test(text) ? '文档公共说明' : text || '文档公共说明';
  }
  const path = [...(Array.isArray(feature.categoryPath) ? feature.categoryPath : []), feature.label || feature.id]
    .map(documentHeading).filter(Boolean);
  for (const [side, items] of Object.entries(feature.documentExamples || {})) {
    const index = items.findIndex(item => item.source === source);
    if (index >= 0) {
      const title = side === 'request' ? (feature.interfaceType === '主动上报' ? '设备上报示例' : '发送示例') : '回复示例';
      path.push(`${title} ${index + 1}`); break;
    }
  }
  return path.join(' / ');
}
