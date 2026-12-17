export default function Logo({ size = 30 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 64 64" aria-hidden="true">
  <defs>
    <linearGradient id="lbg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#4338ca"/><stop offset="1" stopColor="#9333ea"/></linearGradient>
    <linearGradient id="lsp" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#fde68a"/><stop offset="1" stopColor="#f59e0b"/></linearGradient>
  </defs>
  <rect width="64" height="64" rx="15" fill="url(#lbg)"/>
  <path d="M17 10h20l12 12v29a3 3 0 0 1-3 3H17a3 3 0 0 1-3-3V13a3 3 0 0 1 3-3z" fill="#fff"/>
  <path d="M37 10l12 12H40a3 3 0 0 1-3-3z" fill="#c7d2fe"/>
  <rect x="20" y="29" width="22" height="3.4" rx="1.7" fill="#6366f1"/>
  <rect x="20" y="37" width="16" height="3.4" rx="1.7" fill="#a5b4fc"/>
  <rect x="20" y="45" width="19" height="3.4" rx="1.7" fill="#a5b4fc"/>
  <path d="M48 36c.7 5.3 2.7 7.3 8 8-5.3.7-7.3 2.7-8 8-.7-5.3-2.7-7.3-8-8 5.3-.7 7.3-2.7 8-8z" fill="url(#lsp)" stroke="#4338ca" strokeWidth="1.6" strokeLinejoin="round"/>
</svg>
  );
}
