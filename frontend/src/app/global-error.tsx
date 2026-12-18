"use client";

export default function GlobalError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ fontFamily: "system-ui, sans-serif", display: "flex", minHeight: "100vh", alignItems: "center", justifyContent: "center", margin: 0 }}>
        <div style={{ textAlign: "center", maxWidth: 360 }}>
          <h1 style={{ fontSize: 18, fontWeight: 600 }}>Practice Desk hit an unexpected error</h1>
          <p style={{ fontSize: 14, color: "#64748b" }}>Please reload the page. If it keeps happening, contact your firm administrator.</p>
          <button onClick={reset} style={{ marginTop: 16, padding: "6px 12px", border: "1px solid #d4d4d8", borderRadius: 6, background: "white", cursor: "pointer" }}>
            Reload
          </button>
        </div>
      </body>
    </html>
  );
}
