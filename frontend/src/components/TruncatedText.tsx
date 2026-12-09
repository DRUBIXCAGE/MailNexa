"use client";

import { useState } from "react";

interface TruncatedTextProps {
  text: string;
  className?: string;
}

export function TruncatedText({ text, className = "" }: TruncatedTextProps) {
  const [expanded, setExpanded] = useState(false);

  if (!text) return <span>—</span>;

  return (
    <span className={`inline-flex max-w-full min-w-0 items-baseline gap-1 ${className}`}>
      <span
        title={text}
        onClick={() => setExpanded((prev) => !prev)}
        className={expanded ? "break-all" : "mn-truncate cursor-pointer"}
      >
        {text}
      </span>
    </span>
  );
}
