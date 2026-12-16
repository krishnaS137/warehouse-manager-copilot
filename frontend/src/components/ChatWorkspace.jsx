import React, { useEffect, useLayoutEffect, useRef } from "react";
import { ArrowUpRight, Bot, Lock, SendHorizontal, User } from "lucide-react";
import { STARTER_PROMPTS } from "../constants/warehouse.js";
import { formatTextBlocks, formatTimeStamp } from "../utils/formatters.jsx";
import ActionPreviewGate from "./ActionPreviewGate.jsx";

const MAX_COMPOSER_HEIGHT = 200;

/**
 * Primary conversational operations workspace featuring an integrated, auto-expanding
 * ChatGPT/Claude-style multi-line composer, starter prompts, and Action Preview Gate.
 */
export default function ChatWorkspace({
  turns,
  preview,
  editMode,
  editPrompt,
  input,
  busy,
  onChangeInput,
  onSendChat,
  onApprove,
  onReject,
  onStartEdit,
  onCancelEdit,
  onChangeEditPrompt,
  onSaveEdit,
}) {
  const transcriptEndRef = useRef(null);
  const textareaRef = useRef(null);
  const isEmpty = turns.length === 0 && !preview;
  const isLocked = Boolean(preview);

  useEffect(() => {
    if (!isEmpty) {
      transcriptEndRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [turns, preview, busy, isEmpty]);

  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "0px";
    const nextHeight = Math.min(el.scrollHeight, MAX_COMPOSER_HEIGHT);
    el.style.height = `${Math.max(nextHeight, 26)}px`;
  }, [input, isEmpty]);

  function handleSubmit(e) {
    e.preventDefault();
    onSendChat(input);
  }

  function handleKeyDown(e) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (!isLocked && !busy && input.trim()) {
        onSendChat(input);
      }
    }
  }

  function renderComposer() {
    return (
      <form
        className={`composer-box ${isLocked ? "composer-locked" : ""}`}
        onSubmit={handleSubmit}
        onClick={(e) => {
          if (e.target.closest("button")) return;
          if (!isLocked && !busy) textareaRef.current?.focus();
        }}
      >
        <label htmlFor="chat-composer" className="sr-only">
          Message Warehouse Copilot
        </label>

        <textarea
          ref={textareaRef}
          id="chat-composer"
          name="message"
          rows={1}
          value={input}
          onChange={(e) => onChangeInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={
            isLocked
              ? "Chat locked — Approve, Edit, or Reject the pending preview above."
              : "Ask any question or request an action (e.g., “Assign replenishment for Instant Coffee to Ravi”)…"
          }
          disabled={isLocked || busy}
          autoComplete="off"
        />

        <div className="composer-footer">
          <div className="composer-hint">
            {isLocked ? (
              <span className="composer-lock-note">
                <Lock size={13} strokeWidth={2.1} aria-hidden="true" />
                <span>Approval gate active</span>
              </span>
            ) : (
              <span>Enter to send, Shift+Enter for new line</span>
            )}
          </div>

          <button
            type="submit"
            className="btn-primary composer-send-btn"
            disabled={isLocked || busy || !input.trim()}
          >
            <SendHorizontal size={15} strokeWidth={2.1} aria-hidden="true" />
            <span>{busy ? "Working…" : "Send"}</span>
          </button>
        </div>
      </form>
    );
  }

  return (
    <main id="main-workspace" className={`chat-stage ${isEmpty ? "chat-stage-empty" : ""}`}>
      {isEmpty ? (
        <div className="empty-scroll">
          <div className="empty-hero">
            <div className="empty-hero-head">
              <h1>Good shift, Manager.</h1>
              <p>
                Ask operational questions across inbound, stock, zones, picking, and staffing — or request any action.
                Every business write waits for your explicit preview approval.
              </p>
            </div>

            {renderComposer()}

            <div className="starter-grid" aria-label="Suggested operational queries">
              {STARTER_PROMPTS.map((s) => (
                <button
                  key={s.code}
                  type="button"
                  className="starter-card"
                  disabled={isLocked || busy}
                  onClick={() => onSendChat(s.text)}
                >
                  <div className="starter-card-top">
                    <span className="starter-code">{s.code}</span>
                    <ArrowUpRight size={15} strokeWidth={2} aria-hidden="true" className="starter-arrow" />
                  </div>
                  <strong className="starter-title">{s.label}</strong>
                  <span className="starter-text">{s.text}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="transcript-area">
            <div className="chat-column messages">
              {turns.map((t) => {
                const isManager = t.role === "MANAGER";
                const timestamp = formatTimeStamp(t.created_at);
                return (
                  <div key={t.turn_no} className={`msg-row ${isManager ? "row-user" : "row-ai"}`}>
                    <div className={`msg-bubble ${isManager ? "bubble-user" : "bubble-ai"}`}>
                      <div className="msg-meta">
                        <span className="msg-author">
                          {isManager ? (
                            <User size={13} strokeWidth={2.2} aria-hidden="true" />
                          ) : (
                            <Bot size={13} strokeWidth={2.2} aria-hidden="true" />
                          )}
                          <span>{isManager ? "Warehouse Manager" : "Copilot"}</span>
                        </span>
                        {timestamp && <span className="mono msg-time">{timestamp}</span>}
                      </div>
                      <div className="msg-body">{formatTextBlocks(t.text)}</div>
                    </div>
                  </div>
                );
              })}

              {busy && (
                <div className="msg-row row-ai" role="status" aria-live="polite">
                  <div className="msg-bubble bubble-ai thinking">
                    <span className="pulse-dot" aria-hidden="true" />
                    <span>Analyzing warehouse records and validating constraints…</span>
                  </div>
                </div>
              )}
              <div ref={transcriptEndRef} />
            </div>
          </div>

          <div className="chat-dock">
            <div className="chat-column chat-dock-inner">
              <ActionPreviewGate
                preview={preview}
                editMode={editMode}
                editPrompt={editPrompt}
                busy={busy}
                onApprove={onApprove}
                onReject={onReject}
                onStartEdit={onStartEdit}
                onCancelEdit={onCancelEdit}
                onChangeEditPrompt={onChangeEditPrompt}
                onSaveEdit={onSaveEdit}
              />

              {renderComposer()}
            </div>
          </div>
        </>
      )}
    </main>
  );
}
