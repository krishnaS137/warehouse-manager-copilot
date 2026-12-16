import React from "react";

const INLINE_PATTERN = /(\*\*[^*]+\*\*|`[^`]+`)/g;

function renderInlineSegments(line) {
  return line.split(INLINE_PATTERN).map((seg, idx) => {
    if (seg.startsWith("**") && seg.endsWith("**")) {
      return <strong key={idx}>{seg.slice(2, -2)}</strong>;
    }
    if (seg.startsWith("`") && seg.endsWith("`")) {
      return (
        <code key={idx} className="inline-code">
          {seg.slice(1, -1)}
        </code>
      );
    }
    return seg;
  });
}

/**
 * Renders lightweight markdown-like Copilot output (paragraphs, bullets, bold, inline code)
 * without using dangerouslySetInnerHTML.
 */
export function formatTextBlocks(text) {
  if (!text) return null;
  const lines = text.split("\n");
  const blocks = [];
  let bulletGroup = [];

  const flushBullets = (keyPrefix) => {
    if (bulletGroup.length === 0) return;
    blocks.push(
      <ul key={`${keyPrefix}-ul`} className="md-list">
        {bulletGroup.map((item, idx) => (
          <li key={idx}>{renderInlineSegments(item)}</li>
        ))}
      </ul>
    );
    bulletGroup = [];
  };

  lines.forEach((line, i) => {
    const trimmed = line.trim();
    if (!trimmed) {
      flushBullets(`b-${i}`);
      return;
    }
    if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
      bulletGroup.push(trimmed.slice(2));
      return;
    }
    flushBullets(`p-${i}`);
    blocks.push(
      <p key={`p-${i}`} className="md-line">
        {renderInlineSegments(line)}
      </p>
    );
  });

  flushBullets("end");
  return blocks;
}

/**
 * Formats an ISO timestamp string cleanly while staying safe on unexpected strings.
 */
export function formatTimeStamp(isoString) {
  if (!isoString || typeof isoString !== "string") return "";
  if (isoString.length >= 19 && isoString[10] === "T") {
    return `${isoString.slice(11, 19)}Z`;
  }
  return isoString;
}
