"use client";
import { useState } from "react";

/** Developer details. Leave a value empty ("") to hide that item. */
const DEV = {
  name: "Md. Aminul Islam",
  role: "Senior AI Engineer",
  photo: "/developer.jpg",
  github: "itsmeaminul",
  linkedin: "md-aminul88",
  email: "itsmeaminul@gmail.com",
  phone: "+880 1746 018788",
  repo: "https://github.com/itsmeaminul/Document-Intelligence-System",
};

const P = { width: 18, height: 18, viewBox: "0 0 24 24", "aria-hidden": true } as const;
const Icons = {
  github: <svg {...P} fill="currentColor"><path d="M12 .5a12 12 0 0 0-3.8 23.4c.6.1.8-.3.8-.6v-2.1c-3.3.7-4-1.6-4-1.6-.6-1.4-1.4-1.8-1.4-1.8-1.1-.7.1-.7.1-.7 1.2.1 1.9 1.2 1.9 1.2 1.1 1.9 2.9 1.3 3.6 1 .1-.8.4-1.3.8-1.6-2.7-.3-5.5-1.3-5.5-5.9 0-1.3.5-2.4 1.2-3.2-.1-.3-.5-1.5.1-3.2 0 0 1-.3 3.3 1.2a11.5 11.5 0 0 1 6 0C17.3 4.6 18.3 5 18.3 5c.7 1.7.2 2.9.1 3.2.8.8 1.2 1.9 1.2 3.2 0 4.6-2.8 5.6-5.5 5.9.4.4.8 1.1.8 2.2v3.3c0 .3.2.7.8.6A12 12 0 0 0 12 .5Z" /></svg>,
  linkedin: <svg {...P} fill="currentColor"><path d="M20.4 2H3.6C2.7 2 2 2.7 2 3.6v16.8c0 .9.7 1.6 1.6 1.6h16.8c.9 0 1.6-.7 1.6-1.6V3.6c0-.9-.7-1.6-1.6-1.6ZM8 19H5V9.5h3V19ZM6.5 8.2a1.7 1.7 0 1 1 0-3.5 1.7 1.7 0 0 1 0 3.5ZM19 19h-3v-4.6c0-1.1 0-2.5-1.5-2.5S12.7 13 12.7 14.3V19h-3V9.5h2.8v1.3h.1c.4-.7 1.4-1.5 2.8-1.5 3 0 3.6 2 3.6 4.6V19Z" /></svg>,
  email: <svg {...P} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="3" y="5" width="18" height="14" rx="2" /><path d="m3 7 9 6 9-6" /></svg>,
  phone: <svg {...P} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.5 2.1L8 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7a2 2 0 0 1 1.7 2Z" /></svg>,
  code: <svg {...P} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m16 18 6-6-6-6M8 6l-6 6 6 6" /></svg>,
};

export default function Footer() {
  const [showPhone, setShowPhone] = useState(false);
  return (
    <footer className="foot">
      <div className="foot-in">
        <div className="foot-dev">
          <span>Built by</span>
          <a className="foot-me" href={DEV.linkedin ? `https://www.linkedin.com/in/${DEV.linkedin}` : `https://github.com/${DEV.github}`}
             target="_blank" rel="noreferrer" title={`${DEV.name} — profile`}>
            {DEV.photo && <img className="foot-avatar" src={DEV.photo} alt="" width={32} height={32} />}
            <span><b className="me-name">{DEV.name}</b>{DEV.role ? <span className="me-role"> · {DEV.role}</span> : null}</span>
          </a>
        </div>
        <nav className="foot-links" aria-label="Developer links">
          {DEV.github && <a className="ico" href={`https://github.com/${DEV.github}`} target="_blank" rel="noreferrer" title="GitHub" aria-label="GitHub">{Icons.github}</a>}
          {DEV.linkedin && <a className="ico" href={`https://www.linkedin.com/in/${DEV.linkedin}`} target="_blank" rel="noreferrer" title="LinkedIn" aria-label="LinkedIn">{Icons.linkedin}</a>}
          {DEV.email && <a className="ico" href={`mailto:${DEV.email}`} title={DEV.email} aria-label={`Email ${DEV.email}`}>{Icons.email}</a>}
          {DEV.phone && (showPhone
            ? <a className="ico phone on" href={`tel:${DEV.phone.replace(/\s/g, "")}`} title="Call">{Icons.phone}<span>{DEV.phone}</span></a>
            : <button className="ico" onClick={() => setShowPhone(true)} title="Show contact number" aria-label="Show contact number">{Icons.phone}</button>)}
          {DEV.repo && <a className="ico" href={DEV.repo} target="_blank" rel="noreferrer" title="Source code" aria-label="Source code">{Icons.code}</a>}
          <span className="muted small copy">© {new Date().getFullYear()}</span>
        </nav>
      </div>
    </footer>
  );
}
