import { Kind } from "@/lib/format";

const META: Record<Kind, { label: string; cls: string }> = {
  pdf: { label: "PDF", cls: "k-pdf" },
  image: { label: "IMG", cls: "k-img" },
  sheet: { label: "XLS", cls: "k-xls" },
  other: { label: "FILE", cls: "k-other" },
};

export default function FileIcon({ kind, ext }: { kind: Kind; ext?: string }) {
  const m = META[kind];
  return <div className={`ficon ${m.cls}`}><span>{(ext || m.label).toUpperCase().slice(0, 4)}</span></div>;
}
