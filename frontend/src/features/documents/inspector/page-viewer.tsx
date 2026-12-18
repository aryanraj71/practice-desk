"use client";

import { useEffect, useRef, useState } from "react";
import { ImageOff, Minus, Plus } from "lucide-react";
import type { BBox, PageInfo } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { Spinner } from "@/components/ui/misc";
import { cn } from "@/lib/utils";
import { LAYER_META, type Layer, type Overlay } from "./overlays";

export function PageViewer({ src, page, overlays, layers, highlight, onSelectBox }: {
  src: string | null;
  page: PageInfo;
  overlays: Overlay[];
  layers: Set<Layer>;
  highlight: BBox | null;
  onSelectBox: (b: BBox) => void;
}) {
  const [state, setState] = useState<"loading" | "ok" | "error">(src ? "loading" : "error");
  const [zoom, setZoom] = useState(1);
  const hlRef = useRef<HTMLDivElement>(null);

  useEffect(() => { setState(src ? "loading" : "error"); }, [src]);
  useEffect(() => {
    if (state === "ok" && highlight) hlRef.current?.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
  }, [state, highlight]);

  const pct = (b: BBox) => {
    const w = page.width || 1;
    const h = page.height || 1;
    const x0 = Math.max(0, Math.min(b[0], b[2])), x1 = Math.min(w, Math.max(b[0], b[2]));
    const y0 = Math.max(0, Math.min(b[1], b[3])), y1 = Math.min(h, Math.max(b[1], b[3]));
    return { left: `${(x0 / w) * 100}%`, top: `${(y0 / h) * 100}%`, width: `${((x1 - x0) / w) * 100}%`, height: `${((y1 - y0) / h) * 100}%` };
  };

  const visible = overlays.filter((o) => o.page === page.page_no && o.layer !== "highlight" && layers.has(o.layer as Layer));

  return (
    <div className="relative flex h-full flex-col">
      <div className="absolute right-3 top-3 z-10 flex items-center gap-0.5 rounded-md border bg-background p-0.5 shadow-sm">
        <Button variant="ghost" size="icon-sm" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.5, +(z - 0.25).toFixed(2)))}><Minus /></Button>
        <button type="button" className="w-12 text-center text-2xs text-muted-foreground tnum hover:text-foreground" onClick={() => setZoom(1)} aria-label="Reset zoom">{Math.round(zoom * 100)}%</button>
        <Button variant="ghost" size="icon-sm" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(3, +(z + 0.25).toFixed(2)))}><Plus /></Button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto p-6 scroll-thin">
        <div className="relative mx-auto overflow-hidden bg-background shadow-pop" style={{ width: `${Math.round(zoom * 100)}%`, maxWidth: zoom === 1 ? 900 : undefined, aspectRatio: `${page.width || 1} / ${page.height || 1}` }}>
          {/* Authenticated same-origin image stream; next/image optimisation would bypass the cookie-scoped auth. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          {src ? <img
            src={src}
            alt={`Page ${page.page_no}`}
            className={cn("absolute inset-0 h-full w-full select-none", state !== "ok" && "opacity-0")}
            onLoad={() => setState("ok")}
            onError={() => setState("error")}
            draggable={false}
          /> : null}
          {state === "loading" ? <div className="absolute inset-0 flex items-center justify-center"><Spinner /></div> : null}
          {state === "error" ? (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 text-sm text-muted-foreground">
              <ImageOff className="h-5 w-5" aria-hidden />Page image unavailable
            </div>
          ) : null}
          {state === "ok" ? (
            <>
              {visible.map((o) => (
                <button
                  key={o.id}
                  type="button"
                  title={o.label}
                  aria-label={`${LAYER_META[o.layer as Layer].label}: ${o.label}`}
                  onClick={() => onSelectBox(o.bbox)}
                  className={cn("absolute rounded-[2px] border transition-colors hover:bg-foreground/10", LAYER_META[o.layer as Layer].cls)}
                  style={pct(o.bbox)}
                />
              ))}
              {highlight ? (
                <div ref={hlRef} className="pointer-events-none absolute rounded-[3px] bg-warn/25 ring-2 ring-warn shadow-[0_0_0_4000px_rgba(15,23,42,0.18)]" style={pct(highlight)} aria-label="Highlighted evidence" role="img" />
              ) : null}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
