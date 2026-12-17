import { memo, useEffect, useState } from "react";
import { getJSON, postJSON } from "../api";
import { CodeAction } from "./CodeAction";
import { Icon } from "./icons";
import { Card, Pill } from "./ui";

const RIYA = "riya-7f2a";

/** Riya's lane as the owner reads it: learned from her own week of orders, approved with her 2FA. */
export const LaneCard = memo(function LaneCard() {
  const [card, setCard] = useState<any>(null);
  const [note, setNote] = useState("");
  const load = () =>
    getJSON<any>(`/kavach/lanes/${RIYA}/card`)
      .then(setCard)
      .catch(() => setCard(null));
  useEffect(() => {
    void load();
  }, []);
  const edit = async (delta: number) => {
    const size = Math.max(100, (card?.lane?.max_size ?? 200) + delta);
    const r = await postJSON(`/kavach/lanes/${RIYA}/edit`, { changes: { max_size: size } });
    setNote(r.status === 200 ? `draft v${r.data.version}: size ${size}; approve it to apply` : `refused: ${r.data?.error?.message ?? r.status}`);
    await load();
  };
  if (!card) return null;
  const approved = card.status === "approved";
  return (
    <Card
      icon="shield"
      title={`Lane card · ${card.key}`}
      subtitle="What this key normally does, learned from its own orders. The gate enforces the approved version."
      right={
        <Pill tone={approved ? "good" : "warning"} icon={approved ? "check" : "key"}>
          v{card.version} {card.status}
        </Pill>
      }
    >
      <dl className="grid grid-cols-[8.5rem_1fr] gap-x-3 gap-y-1.5 text-[0.84rem]">
        {(card.items ?? []).map((item: any) => (
          <div key={item.label} className="contents">
            <dt className="faint">{item.label}</dt>
            <dd className="font-semibold">{item.value}</dd>
          </div>
        ))}
      </dl>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {!approved ? (
          <CodeAction
            label={`Approve v${card.version}`}
            onSubmit={async (code) => {
              const r = await postJSON(`/kavach/lanes/${RIYA}/approve`, { version: card.version, code });
              await load();
              return r.status === 200 ? "approved: the gate enforces it now" : `refused: ${r.data?.error?.message ?? r.data?.error?.code ?? r.status}`;
            }}
          />
        ) : null}
        <button className="btn btn-sm" onClick={() => void edit(-100)}>
          <Icon name="chevron" size={13} className="rotate-90" /> Tighten size
        </button>
        <button className="btn btn-sm" onClick={() => void edit(100)}>
          <Icon name="chevron" size={13} className="-rotate-90" /> Widen size
        </button>
        {note ? <span className="muted text-xs">{note}</span> : null}
      </div>
    </Card>
  );
});
