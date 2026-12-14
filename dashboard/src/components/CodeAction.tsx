import { useState } from "react";
import { Icon } from "./icons";

/** A button that asks for the owner's 6-digit TOTP code first: every way back from a ladder level, every approval. */
export function CodeAction({
  label,
  onSubmit,
  tone = "primary",
}: {
  label: string;
  onSubmit: (code: string) => Promise<string>;
  tone?: "primary" | "plain";
}) {
  const [open, setOpen] = useState(false);
  const [code, setCode] = useState("");
  const [message, setMessage] = useState("");
  if (!open) {
    return (
      <span className="inline-flex items-center gap-2">
        <button className={`btn btn-sm ${tone === "primary" ? "btn-primary" : ""}`} onClick={() => setOpen(true)}>
          <Icon name="key" size={14} />
          {label}
        </button>
        {message ? <span className="muted text-xs">{message}</span> : null}
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-2">
      <input
        className="code"
        inputMode="numeric"
        autoFocus
        maxLength={6}
        placeholder="000000"
        value={code}
        onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
      />
      <button
        className="btn btn-sm btn-primary"
        disabled={code.length !== 6}
        onClick={async () => {
          setMessage(await onSubmit(code));
          setCode("");
          setOpen(false);
        }}
      >
        Confirm
      </button>
      <button className="btn btn-sm" onClick={() => setOpen(false)}>
        Cancel
      </button>
    </span>
  );
}
