"use client";
import { useState } from "react";
import {
  DndContext, DragOverlay, KeyboardSensor, PointerSensor, closestCenter, useDraggable, useDroppable, useSensor, useSensors,
  type DragEndEvent, type DragStartEvent,
} from "@dnd-kit/core";
import { SortableContext, arrayMove, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { GripVertical, LogIn, LogOut, Plus, ShieldAlert, Trash2, Clock, Scale, X } from "lucide-react";
import type { Condition, Indicator } from "@/lib/api";
import { cn } from "@/lib/format";
import { OPS, templates, uid, type BuilderModel, type Cond, type Side } from "./model";
import { OperandPicker } from "./OperandPicker";

type Props = { model: BuilderModel; onChange: (m: BuilderModel) => void; indicators: Indicator[]; indicatorsError?: string | null };

export function VisualBuilder({ model, onChange, indicators, indicatorsError }: Props) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const [activeLabel, setActiveLabel] = useState<string | null>(null);

  const findSide = (id: string): Side | null => {
    if (id === "entry" || id === "exit") return id;
    if (model.entry.conditions.some((c) => c.__id === id)) return "entry";
    if (model.exit.conditions.some((c) => c.__id === id)) return "exit";
    return null;
  };
  const setConds = (side: Side, conds: Cond[], base: BuilderModel = model) => ({ ...base, [side]: { ...base[side], conditions: conds } }) as BuilderModel;

  const addCond = (side: Side, c: Condition, index?: number) => {
    const list = [...model[side].conditions];
    list.splice(index ?? list.length, 0, { ...c, __id: uid() });
    onChange(setConds(side, list));
  };
  const updateCond = (side: Side, id: string, c: Partial<Condition>) =>
    onChange(setConds(side, model[side].conditions.map((x) => (x.__id === id ? { ...x, ...c } : x))));
  const removeCond = (side: Side, id: string) => onChange(setConds(side, model[side].conditions.filter((x) => x.__id !== id)));

  const onDragStart = (e: DragStartEvent) => {
    const id = String(e.active.id);
    if (id.startsWith("palette:")) setActiveLabel(templates.find((t) => `palette:${t.key}` === id)?.label ?? "Block");
    else setActiveLabel("Condition");
  };
  const onDragEnd = (e: DragEndEvent) => {
    setActiveLabel(null);
    const { active, over } = e;
    if (!over) return;
    const aid = String(active.id), oid = String(over.id);
    const toSide = findSide(oid);
    if (!toSide) return;
    const toList = model[toSide].conditions;
    const overIndex = oid === toSide ? toList.length : toList.findIndex((c) => c.__id === oid);
    if (aid.startsWith("palette:")) {
      const t = templates.find((x) => `palette:${x.key}` === aid);
      if (t) addCond(toSide, t.make(), overIndex < 0 ? undefined : overIndex);
      return;
    }
    const fromSide = findSide(aid);
    if (!fromSide) return;
    if (fromSide === toSide) {
      const from = toList.findIndex((c) => c.__id === aid);
      if (from !== overIndex && overIndex >= 0) onChange(setConds(toSide, arrayMove(toList, from, Math.min(overIndex, toList.length - 1))));
    } else {
      const moving = model[fromSide].conditions.find((c) => c.__id === aid)!;
      const next = setConds(fromSide, model[fromSide].conditions.filter((c) => c.__id !== aid));
      const dest = [...toList]; dest.splice(overIndex < 0 ? dest.length : overIndex, 0, moving);
      onChange(setConds(toSide, dest, next));
    }
  };

  const r = model.risk;
  const setRisk = (p: Partial<BuilderModel["risk"]>) => onChange({ ...model, risk: { ...r, ...p } });
  const numOrNull = (v: string) => (v === "" ? null : Number(v));

  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragStart={onDragStart} onDragEnd={onDragEnd} onDragCancel={() => setActiveLabel(null)}>
      <div className="grid gap-5 xl:grid-cols-[210px_minmax(0,1fr)]">
        {/* Palette */}
        <aside aria-label="Block palette" className="space-y-3">
          <div className="label">Blocks</div>
          <p className="text-xs text-subtle">Drag a block into Entry or Exit — or use the + buttons. Keyboard: focus a handle, press Space, use arrows.</p>
          <ul className="space-y-2">
            {templates.map((t) => <PaletteItem key={t.key} id={`palette:${t.key}`} label={t.label} hint={t.hint} />)}
          </ul>
          {indicatorsError && <p role="status" className="rounded-lg border border-warn/40 bg-warn/10 p-2 text-[11px] text-warn">Indicator catalogue unavailable: {indicatorsError}</p>}
          {!indicatorsError && indicators.length > 0 && <p className="text-[11px] text-subtle">{indicators.length} indicators loaded from the library.</p>}
        </aside>

        {/* Canvas */}
        <div className="min-w-0 space-y-5">
          <Group side="entry" model={model} onChange={onChange} indicators={indicators} icon={<LogIn size={15} />} title="Entry"
            onAdd={() => addCond("entry", templates[0].make())} onUpdate={updateCond} onRemove={removeCond} />
          <Group side="exit" model={model} onChange={onChange} indicators={indicators} icon={<LogOut size={15} />} title="Exit"
            onAdd={() => addCond("exit", { ...templates[0].make(), op: "crosses_below" })} onUpdate={updateCond} onRemove={removeCond} />
        </div>

        {/* Risk / sizing / session */}
        <aside className="grid gap-4 md:grid-cols-3 xl:col-span-2" aria-label="Risk, sizing and session">
          <section className="panel p-4">
            <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><ShieldAlert size={15} className="text-accent" /> Risk</h3>
            <div className="grid grid-cols-3 gap-2">
              <NumField label="Stop-loss %" value={r.stop_loss_pct} onChange={(v) => setRisk({ stop_loss_pct: numOrNull(v) })} />
              <NumField label="Target %" value={r.target_pct} onChange={(v) => setRisk({ target_pct: numOrNull(v) })} />
              <NumField label="Trailing %" value={r.trailing_sl_pct} onChange={(v) => setRisk({ trailing_sl_pct: numOrNull(v) })} />
            </div>
            <div className="mt-4">
              <div className="mb-2 flex items-center justify-between"><span className="text-xs font-medium text-muted">Partial booking</span>
                <button className="text-xs text-accent hover:underline" onClick={() => setRisk({ partial_booking: [...r.partial_booking, { at_pct: 1, qty_pct: 50 }] })}>+ Add</button></div>
              {r.partial_booking.length === 0 && <p className="text-[11px] text-subtle">Exit all quantity at target.</p>}
              <ul className="space-y-1.5">
                {r.partial_booking.map((pb, i) => (
                  <li key={i} className="flex items-center gap-1.5 text-xs">
                    <span className="text-subtle">at</span>
                    <input aria-label={`Partial ${i + 1} trigger percent`} type="number" step="0.1" className="input num h-7 w-16 px-2 py-0 text-xs" value={pb.at_pct}
                      onChange={(e) => setRisk({ partial_booking: r.partial_booking.map((x, j) => (j === i ? { ...x, at_pct: Number(e.target.value) } : x)) })} />
                    <span className="text-subtle">% book</span>
                    <input aria-label={`Partial ${i + 1} quantity percent`} type="number" step="1" className="input num h-7 w-16 px-2 py-0 text-xs" value={pb.qty_pct}
                      onChange={(e) => setRisk({ partial_booking: r.partial_booking.map((x, j) => (j === i ? { ...x, qty_pct: Number(e.target.value) } : x)) })} />
                    <span className="text-subtle">% qty</span>
                    <button className="ml-auto text-subtle hover:text-down" aria-label={`Remove partial ${i + 1}`} onClick={() => setRisk({ partial_booking: r.partial_booking.filter((_, j) => j !== i) })}><X size={13} /></button>
                  </li>
                ))}
              </ul>
            </div>
          </section>
          <section className="panel p-4">
            <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><Scale size={15} className="text-accent" /> Position sizing</h3>
            <div className="grid grid-cols-[1fr_96px] gap-2">
              <select aria-label="Sizing mode" className="input h-9 text-xs" value={model.sizing.mode} onChange={(e) => onChange({ ...model, sizing: { ...model.sizing, mode: e.target.value as BuilderModel["sizing"]["mode"] } })}>
                <option value="pct_capital">% of capital</option><option value="fixed_qty">Fixed quantity</option><option value="fixed_amount">Fixed amount (₹)</option>
              </select>
              <input aria-label="Sizing value" type="number" step="any" className="input num h-9 text-xs" value={model.sizing.value} onChange={(e) => onChange({ ...model, sizing: { ...model.sizing, value: Number(e.target.value) } })} />
            </div>
          </section>
          <section className="panel p-4">
            <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold"><Clock size={15} className="text-accent" /> Session (IST)</h3>
            <div className="grid grid-cols-3 gap-2">
              {(["start", "end", "square_off"] as const).map((k) => (
                <label key={k} className="space-y-1 text-[11px] text-subtle">
                  <span className="block">{k === "square_off" ? "Square-off" : k[0].toUpperCase() + k.slice(1)}</span>
                  <input type="time" className="input num h-8 px-1.5 py-0 text-xs" value={model.session[k]} onChange={(e) => onChange({ ...model, session: { ...model.session, [k]: e.target.value } })} />
                </label>
              ))}
            </div>
          </section>
        </aside>
      </div>
      <DragOverlay>{activeLabel && <div className="glass px-3 py-2 text-sm shadow-glow">{activeLabel}</div>}</DragOverlay>
    </DndContext>
  );
}

function PaletteItem({ id, label, hint }: { id: string; label: string; hint: string }) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({ id });
  return (
    <li ref={setNodeRef} {...attributes} {...listeners} aria-label={`Drag block: ${label}`}
      className={cn("cursor-grab touch-none rounded-xl border border-line bg-surface p-3 transition hover:border-accent/50 active:cursor-grabbing", isDragging && "opacity-40")}>
      <div className="flex items-center gap-2 text-sm font-medium"><GripVertical size={14} className="text-subtle" />{label}</div>
      <div className="mt-1 pl-[22px] text-[11px] text-subtle">{hint}</div>
    </li>
  );
}

function Group({ side, model, onChange, indicators, icon, title, onAdd, onUpdate, onRemove }: {
  side: Side; model: BuilderModel; onChange: (m: BuilderModel) => void; indicators: Indicator[]; icon: React.ReactNode; title: string;
  onAdd: () => void; onUpdate: (s: Side, id: string, c: Partial<Condition>) => void; onRemove: (s: Side, id: string) => void;
}) {
  const g = model[side];
  const { setNodeRef, isOver } = useDroppable({ id: side });
  return (
    <section aria-label={`${title} conditions`} className={cn("panel p-4 transition", isOver && "border-accent/60 shadow-glow")}>
      <header className="mb-3 flex flex-wrap items-center gap-3">
        <h3 className="flex items-center gap-2 text-sm font-semibold"><span className="text-accent">{icon}</span>{title}</h3>
        {side === "entry" && (
          <div className="inline-flex rounded-lg border border-line p-0.5 text-xs" role="radiogroup" aria-label="Trade side">
            {(["long", "short"] as const).map((s) => (
              <button key={s} role="radio" aria-checked={model.entry.side === s} onClick={() => onChange({ ...model, entry: { ...model.entry, side: s } })}
                className={cn("rounded-md px-2.5 py-1 capitalize", model.entry.side === s ? (s === "long" ? "bg-up/15 text-up" : "bg-down/15 text-down") : "text-muted")}>{s}</button>
            ))}
          </div>
        )}
        <div className="inline-flex rounded-lg border border-line p-0.5 text-xs" role="radiogroup" aria-label={`${title} logic`}>
          {(["AND", "OR"] as const).map((l) => (
            <button key={l} role="radio" aria-checked={g.logic === l} onClick={() => onChange({ ...model, [side]: { ...g, logic: l } } as BuilderModel)}
              className={cn("num rounded-md px-2.5 py-1", g.logic === l ? "bg-accent/15 text-accent" : "text-muted")}>{l}</button>
          ))}
        </div>
        <span className="text-xs text-subtle">{g.logic === "AND" ? "all conditions must be true" : "any condition triggers"}</span>
        <button className="btn-ghost ml-auto h-8 px-2.5 text-xs" onClick={onAdd}><Plus size={13} /> Condition</button>
      </header>
      <div ref={setNodeRef} className="min-h-[64px]">
        <SortableContext id={side} items={g.conditions.map((c) => c.__id)} strategy={verticalListSortingStrategy}>
          {g.conditions.length === 0 ? (
            <div className="grid h-16 place-items-center rounded-xl border border-dashed border-line text-xs text-subtle">Drop a block here</div>
          ) : (
            <ol className="space-y-2">
              {g.conditions.map((c, i) => (
                <SortableCond key={c.__id} c={c} index={i} logic={g.logic} indicators={indicators}
                  onChange={(p) => onUpdate(side, c.__id, p)} onRemove={() => onRemove(side, c.__id)} />
              ))}
            </ol>
          )}
        </SortableContext>
      </div>
    </section>
  );
}

function SortableCond({ c, index, logic, indicators, onChange, onRemove }: { c: Cond; index: number; logic: string; indicators: Indicator[]; onChange: (p: Partial<Condition>) => void; onRemove: () => void }) {
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, transform, transition, isDragging } = useSortable({ id: c.__id });
  return (
    <li ref={setNodeRef} style={{ transform: CSS.Transform.toString(transform), transition }} className={cn("relative", isDragging && "z-10 opacity-60")}>
      {index > 0 && <div className="num -mt-1 mb-1 pl-9 text-[10px] font-semibold tracking-widest text-accent">{logic}</div>}
      <div className="flex items-start gap-2 rounded-xl border border-line bg-raised/40 p-2">
        <button ref={setActivatorNodeRef} {...attributes} {...listeners} aria-label={`Reorder condition ${index + 1}`} className="mt-2 cursor-grab touch-none rounded p-1 text-subtle hover:text-fg">
          <GripVertical size={15} />
        </button>
        <div className="flex min-w-0 flex-1 flex-col gap-2 lg:flex-row lg:items-start">
          <OperandPicker label={`Condition ${index + 1} left`} value={c.left} indicators={indicators} onChange={(left) => onChange({ left })} />
          <select aria-label={`Condition ${index + 1} operator`} className="input h-9 shrink-0 text-xs lg:mt-2.5 lg:w-[128px]" value={c.op} onChange={(e) => onChange({ op: e.target.value as Condition["op"] })}>
            {OPS.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
          </select>
          <OperandPicker label={`Condition ${index + 1} right`} value={c.right} indicators={indicators} onChange={(right) => onChange({ right })} />
        </div>
        <button onClick={onRemove} aria-label={`Remove condition ${index + 1}`} className="mt-2 rounded p-1 text-subtle hover:text-down"><Trash2 size={14} /></button>
      </div>
    </li>
  );
}

function NumField({ label, value, onChange }: { label: string; value: number | null; onChange: (v: string) => void }) {
  return (
    <label className="space-y-1 text-[11px] text-subtle">
      <span className="block">{label}</span>
      <input type="number" step="0.1" min="0" placeholder="off" className="input num h-8 px-2 py-0 text-xs" value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}
