'use client';

import { saveAs } from 'file-saver';
import { plain } from './render';
import { romanFor } from './sections';
import type { PaperDetail } from './types';

const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'paper';

export function downloadText(name: string, text: string, type = 'text/plain') {
  saveAs(new Blob([text], { type: `${type};charset=utf-8` }), name);
}

export function exportMarkdown(p: PaperDetail) {
  const lines = [`# ${p.paper.title}`, ''];
  if (p.authors.length) lines.push(p.authors.map((a) => [a.name, a.institution].filter(Boolean).join(', ')).join(' · '), '');
  for (const s of p.sections) {
    if (!s.content?.trim()) continue;
    const roman = romanFor(s.section_key);
    lines.push(`## ${roman ? `${roman}. ` : ''}${s.heading}`, '', s.content.trim(), '');
  }
  downloadText(`${slug(p.paper.title)}.md`, lines.join('\n'), 'text/markdown');
}

export async function exportDocx(p: PaperDetail) {
  const { Document, Packer, Paragraph, TextRun, HeadingLevel, AlignmentType } = await import('docx');
  const body: InstanceType<typeof Paragraph>[] = [
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 }, children: [new TextRun({ text: p.paper.title, bold: true, size: 40, font: 'Times New Roman' })] }),
  ];
  for (const a of p.authors) {
    body.push(new Paragraph({ alignment: AlignmentType.CENTER, children: [
      new TextRun({ text: a.name, size: 22, font: 'Times New Roman' }),
      ...(a.department || a.institution ? [new TextRun({ text: `, ${[a.department, a.institution].filter(Boolean).join(', ')}`, italics: true, size: 20, font: 'Times New Roman' })] : []),
    ] }));
  }
  for (const s of p.sections) {
    if (!s.content?.trim()) continue;
    const roman = romanFor(s.section_key);
    body.push(new Paragraph({ heading: HeadingLevel.HEADING_2, spacing: { before: 320, after: 120 }, children: [new TextRun({ text: `${roman ? `${roman}. ` : ''}${s.heading}`.toUpperCase(), bold: true, size: 22, font: 'Times New Roman' })] }));
    for (const para of plain(s.content).split(/\n\s*\n|\n(?=\s*(?:[-*•]|\d+[.)])\s)/)) {
      const t = para.replace(/^\s*[-*•]\s+/, '• ').trim();
      if (t) body.push(new Paragraph({ alignment: AlignmentType.JUSTIFIED, spacing: { after: 120 }, children: [new TextRun({ text: t, size: 21, font: 'Times New Roman' })] }));
    }
  }
  const doc = new Document({ sections: [{ properties: {}, children: body }] });
  saveAs(await Packer.toBlob(doc), `${slug(p.paper.title)}.docx`);
}

export function exportLatex(title: string, latex: string) {
  downloadText(`${slug(title)}.tex`, latex, 'application/x-tex');
}
