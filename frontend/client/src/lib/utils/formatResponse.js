function formatJsonObject(obj, depth = 0) {
  let html = '';
  const indent = `margin-left: ${depth * 16}px;`;

  for (const [key, value] of Object.entries(obj)) {
    if (["tool_call", "mcp_id", "mcp_name", "tool_name", "params", "status"].includes(key)) {
      continue;
    }

    const cleanKey = key.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase());

    if (typeof value === 'string') {
      html += `<div style="${indent} margin-bottom: 8px;">
                 <strong style="color: #ffffff;">${cleanKey}:</strong> ${linkifyText(value)}
               </div>`;
    } else if (Array.isArray(value)) {
      html += `<div style="${indent} font-weight: bold; color: #ffffff; margin-top: 8px; margin-bottom: 4px;">${cleanKey}</div>`;
      html += `<ul style="${indent} margin-top: 4px; padding-left: 16px; list-style-type: disc;">`;
      value.forEach(item => {
        if (typeof item === 'object' && item !== null) {
          html += `<li style="margin-bottom: 4px;">${formatJsonObject(item, depth + 1)}</li>`;
        } else {
          html += `<li style="margin-bottom: 4px;">${linkifyText(String(item))}</li>`;
        }
      });
      html += '</ul>';
    } else if (typeof value === 'object' && value !== null) {
      html += `<div style="${indent} font-weight: bold; color: #ffffff; margin-top: 12px; margin-bottom: 4px;">${cleanKey}</div>`;
      html += formatJsonObject(value, depth + 1);
    }
  }
  return html;
}

function linkifyText(text) {
  if (!text) return '';
  const escaped = String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
  return escaped.replace(/https?:\/\/[^\s"'<>)\\]+/g, (url) => {
    const clean = url.replace(/[.,;:!?]+$/, '');
    return `<a href="${clean}" target="_blank" rel="noopener noreferrer" class="text-blue-400 underline break-all">${clean}</a>`;
  });
}

function parseSimpleMarkdown(text) {
  if (!text) return '';

  const linked = linkifyText(text);
  const normalized = linked.replace(/\r\n/g, '\n').replace(/\r/g, '\n');

  // A. Parse Markdown Tables into elegant HTML tables
  let inTable = false;
  const finalLines = [];
  const rawLines = normalized.split('\n');
  for (let line of rawLines) {
    const trimmed = line.trim();
    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      if (trimmed.includes(':---') || trimmed.includes('---:')) {
        continue; // skip alignment lines
      }
      const cells = trimmed.split('|').slice(1, -1).map(c => c.trim());
      if (!inTable) {
        inTable = true;
        finalLines.push('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px; color: #cbd5e1; border: 1px solid #334155;">');
        finalLines.push('<thead><tr style="background-color: #1e293b; border-bottom: 1px solid #334155;">' + cells.map(c => `<th style="padding: 6px 8px; text-align: left; font-weight: bold; color: #ffffff;">${c}</th>`).join('') + '</tr></thead><tbody>');
      } else {
        finalLines.push('<tr style="border-bottom: 1px solid #1e293b;">' + cells.map(c => `<td style="padding: 6px 8px;">${c}</td>`).join('') + '</tr>');
      }
    } else {
      if (inTable) {
        inTable = false;
        finalLines.push('</tbody></table>');
      }
      finalLines.push(line);
    }
  }
  if (inTable) {
    finalLines.push('</tbody></table>');
  }
  
  const parsedText = finalLines.join('\n');

  return parsedText
    // B. Parse Divider Lines (e.g. ---)
    .replace(/^\s*[\-\*_]{3,}\s*$/gm, '<hr style="border: 0; border-top: 1px solid #1e293b; margin: 16px 0;" />')

    // C. Parse Headings (from # to ######)
    .replace(/^\s*(#{1,6})\s+(.+?)\s*$/gm, (match, hashes, text) => {
      const level = hashes.length;
      const size = level === 1 ? '1.35rem' : level === 2 ? '1.2rem' : level === 3 ? '1.05rem' : '0.95rem';
      return `<h3 style="font-size: ${size}; font-weight: bold; color: #ffffff; margin-top: 14px; margin-bottom: 6px;">${text}</h3>`;
    })
    
    // D. Parse Bold text (**text**)
    .replace(/\*\*(.*?)\*\*/g, '<strong style="color: #ffffff; font-weight: 600;">$1</strong>')
    
    // E. Parse Bullet Lists (* item or - item)
    .replace(/^[\*\-]\s+(.+)$/gm, '<li style="margin-bottom: 4px; margin-left: 16px; list-style-type: disc;">$1</li>')
    
    // F. Wrap groups of <li> tags inside a <ul> tag
    .replace(/(<li.*?>.*?<\/li>)/gs, '<ul style="margin-bottom: 10px; padding-left: 4px;">$1</ul>')
    .replace(/<\/ul>\s*<ul.*?>/g, '')
    
    // G. Parse Code blocks (```python ... ```)
    .replace(/```python\n([\s\S]*?)\n```/g, '<pre style="background-color: #020617; border: 1px solid #1e293b; padding: 10px; border-radius: 8px; font-family: monospace; font-size: 11px; color: #cbd5e1; overflow-x: auto; margin-bottom: 10px;">$1</pre>')
    .replace(/```([\s\S]*?)```/g, '<pre style="background-color: #020617; border: 1px solid #1e293b; padding: 10px; border-radius: 8px; font-family: monospace; font-size: 11px; color: #cbd5e1; overflow-x: auto; margin-bottom: 10px;">$1</pre>')
    
    // H. Parse line breaks into clean paragraph tags
    .split('\n\n')
    .map(para => {
      const trimmed = para.trim();
      if (!trimmed) return '';
      if (trimmed.startsWith('<h') || trimmed.startsWith('<ul') || trimmed.startsWith('<pre') || trimmed.startsWith('<table') || trimmed.startsWith('<hr')) {
        return trimmed;
      }
      const htmlPara = trimmed.replace(/\n/g, '<br />');
      return `<p style="margin-bottom: 10px; line-height: 1.55; color: #cbd5e1;">${htmlPara}</p>`;
    })
    .join('\n');
}

export function formatResponse(input) {
  if (!input) return '';

  if (typeof input === 'object') {
    return formatJsonObject(input);
  }

  if (typeof input === 'string' && input.trim().startsWith('{')) {
    try {
      const parsed = JSON.parse(input);
      return formatJsonObject(parsed);
    } catch (_) {
      // Fallback to text parsing
    }
  }

  return parseSimpleMarkdown(input);
}
