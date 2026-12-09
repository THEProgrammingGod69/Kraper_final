'use client';

import { saveAs } from 'file-saver';
import { FLOAT_LINE, captionText, exportText, numberFloats, resolveRefs, stripLegacy, type Numbers } from './figures';
import { plain } from './render';
import { SECTIONS, romanFor } from './sections';
import type { FigureItem, FormattingMode, PaperDetail } from './types';

const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'paper';
const suffix = (mode: FormattingMode) => (mode === 'IEEE' ? 'ieee' : 'springer');

export function downloadText(name: string, text: string, type = 'text/plain') {
  saveAs(new Blob([text], { type: `${type};charset=utf-8` }), name);
}

function sectionNo(key: string, mode: FormattingMode) {
  const r = romanFor(key);
  if (!r || mode === 'IEEE') return r;
  return String(SECTIONS.filter((x) => x.roman).findIndex((x) => x.key === key) + 1);
}

function floats(p: PaperDetail): { items: FigureItem[]; numbers: Numbers } {
  const items = p.figures ?? [];
  const sections = p.sections.filter((s) => s.section_key !== 'references').map((s) => [s.section_key, s.content] as [string, string | null]);
  return { items, numbers: numberFloats(sections, items) };
}

export function exportMarkdown(p: PaperDetail, mode: FormattingMode = 'IEEE') {
  const { items, numbers } = floats(p);
  const lines = [`# ${p.paper.title}`, ''];
  if (p.authors.length) lines.push(p.authors.map((a) => [a.name, a.institution].filter(Boolean).join(', ')).join(' · '), '');
  for (const s of p.sections) {
    if (!s.content?.trim() || s.section_key === 'references') continue;
    const no = sectionNo(s.section_key, mode);
    lines.push(`## ${no ? `${no}${mode === 'IEEE' ? '.' : ''} ` : ''}${s.heading}`, '', exportText(s.content, items, numbers, mode), '');
  }
  if (p.references.length) {
    lines.push('## References', '', ...p.references.map((r) => `${mode === 'IEEE' ? `[${r.position}]` : `${r.position}.`} ${r.raw_citation}`), '');
  }
  downloadText(`${slug(p.paper.title)}-${suffix(mode)}.md`, lines.join('\n'), 'text/markdown');
}

/** Rasterize a server-drawn flowchart SVG to PNG (Word needs a bitmap fallback). */
async function svgToPng(svg: string, scale = 3): Promise<{ png: ArrayBuffer; w: number; h: number } | null> {
  const vb = svg.match(/viewBox="0 0 ([\d.]+) ([\d.]+)"/);
  if (!vb) return null;
  const w = parseFloat(vb[1]), h = parseFloat(vb[2]);
  const url = URL.createObjectURL(new Blob([svg], { type: 'image/svg+xml' }));
  try {
    const img = new Image();
    await new Promise<void>((ok, fail) => { img.onload = () => ok(); img.onerror = () => fail(new Error('svg')); img.src = url; });
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(w * scale); canvas.height = Math.round(h * scale);
    const g = canvas.getContext('2d');
    if (!g) return null;
    g.fillStyle = '#fff'; g.fillRect(0, 0, canvas.width, canvas.height);
    g.drawImage(img, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, 'image/png'));
    return blob ? { png: await blob.arrayBuffer(), w, h } : null;
  } catch { return null; } finally { URL.revokeObjectURL(url); }
}

export async function exportDocx(p: PaperDetail, mode: FormattingMode = 'IEEE') {
  const {
    AlignmentType, BorderStyle, Document, HeadingLevel, ImageRun, Packer, Paragraph, Table, TableCell, TableRow,
    TextRun, WidthType,
  } = await import('docx');
  const { items, numbers } = floats(p);
  const byId = new Map(items.map((it) => [it.id, it]));
  const FONT = 'Times New Roman';
  type Block = InstanceType<typeof Paragraph> | InstanceType<typeof Table>;
  const body: Block[] = [
    new Paragraph({ alignment: AlignmentType.CENTER, spacing: { after: 200 }, children: [new TextRun({ text: p.paper.title, bold: mode !== 'IEEE', size: mode === 'IEEE' ? 48 : 28, font: FONT })] }),
  ];
  for (const a of p.authors) {
    body.push(new Paragraph({ alignment: AlignmentType.CENTER, children: [
      new TextRun({ text: a.name, size: 22, font: FONT }),
      ...(a.department || a.institution ? [new TextRun({ text: `, ${[a.department, a.institution].filter(Boolean).join(', ')}`, italics: true, size: 20, font: FONT })] : []),
    ] }));
  }
  const caption = (text: string) => new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 80, after: 200 }, children: [new TextRun({ text, size: 16, font: FONT })] });
  const rule = { style: BorderStyle.SINGLE, size: 4, color: '000000' };
  const none = { style: BorderStyle.NONE, size: 0, color: 'FFFFFF' };

  const floatBlocks = async (id: string): Promise<Block[]> => {
    const it = byId.get(id);
    if (!it || !numbers[id]) return [];
    const cap = captionText(it, numbers[id], mode);
    if (it.kind === 'table' && it.table) {
      const t = it.table;
      const ieee = mode === 'IEEE';
      const cell = (text: string, head: boolean, first: boolean, last: boolean) => new TableCell({
        borders: ieee ? { top: rule, bottom: rule, left: rule, right: rule }
          : { top: first ? rule : none, bottom: head || last ? rule : none, left: none, right: none },
        children: [new Paragraph({ alignment: AlignmentType.CENTER, children: [new TextRun({ text, bold: head, size: 16, font: FONT })] })],
      });
      const rows = [
        new TableRow({ tableHeader: true, children: t.columns.map((c) => cell(c, true, true, false)) }),
        ...t.rows.map((r, i) => new TableRow({ children: t.columns.map((_, j) => cell(r[j] ?? '', false, false, i === t.rows.length - 1)) })),
      ];
      return [caption(cap), new Table({ rows, alignment: AlignmentType.CENTER, width: { size: 100, type: WidthType.PERCENTAGE } }), new Paragraph({ children: [] })];
    }
    const out: Block[] = [];
    if (it.svg) {
      const r = await svgToPng(it.svg);
      if (r) {
        const width = Math.min(460, r.w * (96 / 72) * 1.35);
        out.push(new Paragraph({ alignment: AlignmentType.CENTER, spacing: { before: 200 }, children: [new ImageRun({
          type: 'svg', data: new TextEncoder().encode(it.svg), fallback: { type: 'png', data: r.png },
          transformation: { width, height: width * (r.h / r.w) }, altText: { name: it.id, description: it.caption, title: it.caption },
        })] }));
      }
    }
    out.push(caption(cap));
    return out;
  };

  for (const s of p.sections) {
    if (!s.content?.trim() || s.section_key === 'references') continue;
    const no = sectionNo(s.section_key, mode);
    const heading = `${no ? `${no}${mode === 'IEEE' ? '.' : ''} ` : ''}${s.heading}`;
    body.push(new Paragraph({ heading: HeadingLevel.HEADING_2, spacing: { before: 320, after: 120 }, children: [new TextRun({ text: mode === 'IEEE' ? heading.toUpperCase() : heading, bold: true, size: mode === 'IEEE' ? 20 : 24, font: FONT })] }));
    const text = resolveRefs(stripLegacy(plain(s.content)), numbers, mode);
    for (const para of text.split(/\n\s*\n|\n(?=\s*(?:[-*•]|\d+[.)])\s)|\n(?=\s*\[\[(?:FIGURE|TABLE) )|(?<=\]\])\n/)) {
      const marker = para.trim().match(FLOAT_LINE);
      if (marker) { body.push(...await floatBlocks(marker[2])); continue; }
      const t = para.replace(/^\s*[-*•]\s+/, '• ').trim();
      if (t) body.push(new Paragraph({ alignment: AlignmentType.JUSTIFIED, spacing: { after: 120 }, children: [new TextRun({ text: t, size: 20, font: FONT })] }));
    }
  }
  if (p.references.length) {
    body.push(new Paragraph({ heading: HeadingLevel.HEADING_2, spacing: { before: 320, after: 120 }, children: [new TextRun({ text: mode === 'IEEE' ? 'REFERENCES' : 'References', bold: true, size: mode === 'IEEE' ? 20 : 24, font: FONT })] }));
    for (const r of p.references) {
      body.push(new Paragraph({ spacing: { after: 60 }, children: [new TextRun({ text: `${mode === 'IEEE' ? `[${r.position}]` : `${r.position}.`} ${r.raw_citation}`, size: 16, font: FONT })] }));
    }
  }
  const doc = new Document({ sections: [{ properties: {}, children: body }] });
  saveAs(await Packer.toBlob(doc), `${slug(p.paper.title)}-${suffix(mode)}.docx`);
}

export function exportLatex(title: string, latex: string, mode: FormattingMode = 'IEEE') {
  downloadText(`${slug(title)}-${suffix(mode)}.tex`, latex, 'application/x-tex');
}

export function exportPdf(title: string, mode: FormattingMode, pdf: Blob) {
  saveAs(pdf, `${slug(title)}-${suffix(mode)}.pdf`);
}
