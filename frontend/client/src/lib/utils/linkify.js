export function linkify(text) {
  if (!text) return '';
  const escaped = String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
  return escaped.replace(/https?:\/\/[^\s"'<>)\\]+/g, (url) => {
    const clean = url.replace(/[.,;:!?]+$/, '');
    return `<a href="${clean}" target="_blank" rel="noopener noreferrer" class="text-blue-400 underline break-all">${clean}</a>`;
  });
}
