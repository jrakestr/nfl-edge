"use client";

import { Suspense, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useWindowVirtualizer } from "@tanstack/react-virtual";
import { flexRender, type SortingState } from "@tanstack/react-table";
import {
  getCoreRowModel,
  getSortedRowModel,
  useLegacyTable as useReactTable,
  type LegacyColumnDef as ColumnDef,
} from "@tanstack/react-table/legacy";
import { ArrowDown, ArrowUp, ChevronsUpDown, GripVertical, RotateCcw } from "lucide-react";
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Input } from "@/components/ui/input";
import { MetricLabel, type Metric } from "@/lib/icons";
import { useTableState, type TableState } from "@/lib/table-state";
import { cn } from "@/lib/utils";

export type DataColumn<T> = {
  id: string;
  header: string;
  /** Optional StatRankings-style multi-tier category super-header (e.g., "FANTASY", "PASSING"). */
  group?: string;
  sortable?: boolean;
  align?: "left" | "right";
  metric?: Metric;
  size?: number;
  minSize?: number;
  sortValue?: (row: T) => string | number | null | undefined;
  cell: (row: T) => React.ReactNode;
  /** Optional summary cell rendered in the sticky TableFooter row when any column defines a footer. */
  footer?: React.ReactNode;
  className?: string;
  headClassName?: string;
};

export type FilterAccess<T> = {
  search?: (row: T, q: string) => boolean;
  position?: (row: T) => string | null | undefined;
  team?: (row: T) => string | null | undefined;
  game?: (row: T) => string | null | undefined;
  salary?: (row: T) => number | null | undefined;
  minProj?: (row: T) => number | null | undefined;
  hideUnproj?: (row: T) => number | null | undefined;
  pool?: (row: T) => string | null | undefined;
  health?: (row: T) => string | null | undefined;
};

export type DataTableProps<T> = {
  data: T[];
  columns: DataColumn<T>[];
  getRowId: (row: T) => string;
  empty: string;
  ariaLabel?: string;
  filters?: FilterAccess<T>;
  searchPlaceholder?: string;
  minProjLabel?: string;
  syncUrl?: boolean;
  defaultSort?: { id: string; dir: "asc" | "desc" };
  toolbar?: React.ReactNode;
  /** Keeps the column header (and optional note) under the top bar while the page scrolls. */
  stickyHeader?: boolean;
  tableClassName?: string;
  headerNote?: React.ReactNode;
  onRowClick?: (row: T) => void;
  rowProps?: (row: T, index: number) => React.ComponentProps<typeof TableRow>;
  /** Show only the first N rows after sorting. Omit for all rows. */
  rowLimit?: number;
};

function numOrNull(raw: string): number | null {
  if (raw === "") return null;
  const n = Number(raw);
  return Number.isFinite(n) ? n : null;
}

function applyViewFilters<T>(rows: T[], state: TableState, access?: FilterAccess<T>): T[] {
  if (!access) return rows;
  const q = state.q.trim().toLowerCase();
  const salMin = numOrNull(state.salMin);
  const salMax = numOrNull(state.salMax);
  const minProj = numOrNull(state.minProj);
  return rows.filter((row) => {
    if (q && access.search && !access.search(row, q)) return false;
    if (state.pos && access.position && (access.position(row) ?? "") !== state.pos) return false;
    if (state.team && access.team && (access.team(row) ?? "") !== state.team) return false;
    if (state.game && access.game && (access.game(row) ?? "") !== state.game) return false;
    if (access.salary) {
      const s = access.salary(row);
      if (salMin != null && (s == null || s < salMin)) return false;
      if (salMax != null && (s == null || s > salMax)) return false;
    }
    if (minProj != null && access.minProj) {
      const p = access.minProj(row);
      if (p == null || p < minProj) return false;
    }
    if (state.pool && access.pool && (access.pool(row) ?? "") !== state.pool) return false;
    if (state.health && access.health && (access.health(row) ?? "") !== state.health) return false;
    return true;
  });
}

function applyHideUnproj<T>(rows: T[], state: TableState, access?: FilterAccess<T>): T[] {
  if (!access?.hideUnproj || state.showunproj) return rows;
  return rows.filter((row) => access.hideUnproj!(row) != null);
}

function unique<T>(rows: T[], pick: (row: T) => string | null | undefined): string[] {
  return [...new Set(rows.map(pick).filter((v): v is string => !!v))].sort();
}

type CategorySpan = { group: string; span: number; startColId: string };

function computeCategorySpans<T>(columns: DataColumn<T>[]): CategorySpan[] | null {
  if (!columns.some((c) => Boolean(c.group))) return null;
  const spans: CategorySpan[] = [];
  for (const col of columns) {
    const g = col.group ?? "";
    const last = spans[spans.length - 1];
    if (last && last.group === g) {
      last.span += 1;
    } else {
      spans.push({ group: g, span: 1, startColId: col.id });
    }
  }
  return spans;
}

export function DataTable<T extends object>(props: DataTableProps<T>) {
  return (
    <Suspense
      fallback={
        <section className="card p-4 t-caption" aria-label={props.ariaLabel}>
          {props.empty}
        </section>
      }
    >
      <DataTableInner {...props} />
    </Suspense>
  );
}

function DataTableInner<T extends object>({
  data,
  columns,
  getRowId,
  empty,
  ariaLabel,
  filters,
  searchPlaceholder = "Search",
  minProjLabel = "Min proj",
  syncUrl = true,
  defaultSort,
  toolbar,
  stickyHeader = false,
  tableClassName,
  headerNote,
  onRowClick,
  rowProps,
  rowLimit,
}: DataTableProps<T>) {
  const [state, setState] = useTableState(syncUrl);
  const viewed = useMemo(() => applyViewFilters(data, state, filters), [data, state, filters]);
  const unprojCount = filters?.hideUnproj
    ? viewed.filter((row) => filters.hideUnproj!(row) == null).length
    : 0;
  const filtered = useMemo(() => applyHideUnproj(viewed, state, filters), [viewed, state, filters]);

  const sortId = state.sort ?? defaultSort?.id ?? null;
  const sortDir = state.sort ? state.dir : (defaultSort?.dir ?? "desc");
  const sorting: SortingState = sortId ? [{ id: sortId, desc: sortDir === "desc" }] : [];

  const [columnOrder, setColumnOrder] = useState<string[]>([]);
  const [draggingColId, setDraggingColId] = useState<string | null>(null);
  const [dragOverColId, setDragOverColId] = useState<string | null>(null);

  const orderedColumns = useMemo(() => {
    if (columnOrder.length === 0) return columns;
    const byId = new Map(columns.map((c) => [c.id, c]));
    const seen = new Set<string>();
    const out: DataColumn<T>[] = [];
    for (const id of columnOrder) {
      const col = byId.get(id);
      if (col) {
        out.push(col);
        seen.add(id);
      }
    }
    for (const col of columns) {
      if (!seen.has(col.id)) out.push(col);
    }
    return out;
  }, [columns, columnOrder]);

  const reorderColumn = (sourceId: string, targetId: string) => {
    if (!sourceId || !targetId || sourceId === targetId) return;
    setColumnOrder((prev) => {
      const base = prev.length > 0 ? [...prev] : columns.map((c) => c.id);
      for (const c of columns) {
        if (!base.includes(c.id)) base.push(c.id);
      }
      const fromIdx = base.indexOf(sourceId);
      const toIdx = base.indexOf(targetId);
      if (fromIdx === -1 || toIdx === -1) return prev;
      base.splice(fromIdx, 1);
      base.splice(toIdx, 0, sourceId);
      return base;
    });
  };

  const defs = useMemo<ColumnDef<T>[]>(
    () =>
      orderedColumns.map((col) => ({
        id: col.id,
        accessorFn: (row) => col.sortValue?.(row) ?? "",
        enableSorting: col.sortable !== false,
        header: col.header,
        cell: ({ row }) => col.cell(row.original),
        meta: col,
      })),
    [orderedColumns],
  );

  const table = useReactTable({
    data: filtered,
    columns: defs,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getRowId: (row) => getRowId(row),
    state: { sorting },
    enableSortingRemoval: false,
    onSortingChange: (updater) => {
      const next = typeof updater === "function" ? updater(sorting) : updater;
      const first = next[0];
      if (!first) setState({ sort: null });
      else setState({ sort: first.id, dir: first.desc ? "desc" : "asc" });
    },
  });
  const allRows = table.getRowModel().rows;
  const visibleRows = rowLimit != null ? allRows.slice(0, rowLimit) : allRows;
  const virtual = visibleRows.length > 40;
  const bodyRef = useRef<HTMLTableSectionElement>(null);
  const [scrollMargin, setScrollMargin] = useState(0);
  useLayoutEffect(() => {
    if (virtual) setScrollMargin(bodyRef.current?.offsetTop ?? 0);
  }, [virtual, visibleRows.length]);
  const rowVirtualizer = useWindowVirtualizer({
    count: virtual ? visibleRows.length : 0,
    estimateSize: () => 36,
    overscan: 8,
    scrollMargin,
    enabled: virtual,
  });
  const virtualItems = virtual ? rowVirtualizer.getVirtualItems() : [];
  const padTop = virtualItems.length > 0 ? virtualItems[0]!.start - scrollMargin : 0;
  const padBottom =
    virtualItems.length > 0 ? rowVirtualizer.getTotalSize() - virtualItems[virtualItems.length - 1]!.end : 0;

  const showBar = Boolean(
    filters &&
      (filters.search ||
        filters.position ||
        filters.team ||
        filters.game ||
        filters.salary ||
        filters.minProj ||
        filters.hideUnproj ||
        filters.pool ||
        filters.health),
  );
  const positions = filters?.position ? unique(data, filters.position) : [];
  const teams = filters?.team ? unique(data, filters.team) : [];
  const games = filters?.game ? unique(data, filters.game) : [];
  const pools = filters?.pool ? unique(data, filters.pool) : [];
  const healths = filters?.health ? unique(data, filters.health) : [];

  const [colWidths, setColWidths] = useState<Record<string, number>>({});
  const setColumnWidth = (colId: string, widthPx: number | null) => {
    setColWidths((prev) => {
      if (widthPx == null) {
        const next = { ...prev };
        delete next[colId];
        return next;
      }
      return { ...prev, [colId]: widthPx };
    });
  };

  const scrollRef = useRef<HTMLDivElement>(null);
  const headTableRef = useRef<HTMLTableElement>(null);

  useLayoutEffect(() => {
    if (!stickyHeader) return;
    const scroller = scrollRef.current;
    const head = headTableRef.current;
    if (!scroller || !head) return;
    const bodyTable = scroller.querySelector("table");
    if (!bodyTable) return;

    const apply = () => {
      const src = bodyTable.querySelectorAll("thead tr:last-child th");
      const dst = head.querySelectorAll("thead tr:last-child th");
      head.style.width = `${bodyTable.offsetWidth}px`;
      head.style.transform = `translateX(${-scroller.scrollLeft}px)`;
      src.forEach((cell, i) => {
        const th = dst[i] as HTMLElement | undefined;
        if (!th) return;
        const colId = th.getAttribute("data-col-id");
        const manual = colId ? colWidths[colId] : undefined;
        const w = manual != null ? `${manual}px` : `${cell.getBoundingClientRect().width}px`;
        th.style.width = w;
        th.style.minWidth = w;
        th.style.maxWidth = w;
      });
    };

    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(bodyTable);
    scroller.addEventListener("scroll", apply, { passive: true });
    window.addEventListener("resize", apply);
    return () => {
      ro.disconnect();
      scroller.removeEventListener("scroll", apply);
      window.removeEventListener("resize", apply);
    };
  }, [stickyHeader, filtered, orderedColumns, sortId, sortDir, colWidths]);

  const categorySpans = useMemo(() => computeCategorySpans(orderedColumns), [orderedColumns]);

  const headerRows = (mode: "frozen" | "layout" | "normal") => (
    <TableHeader
      inert={mode === "layout" ? true : undefined}
      aria-hidden={mode === "layout" ? true : undefined}
      className={cn("bg-muted", mode === "frozen" && "sticky")}
      style={mode === "layout" ? { visibility: "collapse" } : undefined}
    >
      {mode !== "layout" && headerNote ? (
        <TableRow className="hover:bg-transparent">
          <TableHead colSpan={orderedColumns.length} resizable={false} className="h-auto bg-muted py-2">
            {headerNote}
          </TableHead>
        </TableRow>
      ) : null}
      {mode !== "layout" && categorySpans ? (
        <TableRow
          role="presentation"
          className="hover:bg-transparent border-b border-border-soft"
          data-slot="category-header-row"
        >
          {categorySpans.map((sp, idx) => (
            <TableHead
              key={`${sp.startColId}-${idx}`}
              role="presentation"
              colSpan={sp.span}
              resizable={false}
              className={cn(
                "h-7 py-1 px-2 text-center t-colhead text-muted-foreground bg-surface-inset",
                idx > 0 && "border-l border-border-soft",
              )}
            >
              {sp.group}
            </TableHead>
          ))}
        </TableRow>
      ) : null}
      {table.getHeaderGroups().map((hg) => (
        <TableRow key={hg.id} className="hover:bg-transparent">
          {hg.headers.map((h) => {
            const col = orderedColumns.find((c) => c.id === h.id);
            const sortable = col?.sortable !== false;
            const active = sortId === h.id;
            const isDragging = draggingColId === h.id;
            const isDragOver = dragOverColId === h.id && draggingColId !== h.id;
            const widthPx = colWidths[h.id] ?? col?.size;
            const widthStyle: React.CSSProperties | undefined =
              widthPx != null
                ? {
                    width: `${widthPx}px`,
                    minWidth: `${widthPx}px`,
                    maxWidth: `${widthPx}px`,
                  }
                : col?.minSize != null
                  ? { minWidth: `${col.minSize}px` }
                  : undefined;
            const label = (
              <span className={cn("inline-flex max-w-full items-end gap-1 whitespace-normal", col?.align === "right" && "ml-auto text-right")}>
                {mode !== "layout" ? (
                  <GripVertical
                    size={13}
                    strokeWidth={1.5}
                    aria-hidden
                    data-slot="column-drag-grip"
                    className="shrink-0 cursor-grab opacity-0 transition-opacity group-hover/th:opacity-60 active:cursor-grabbing"
                  />
                ) : null}
                <span>{col?.metric ? <MetricLabel metric={col.metric}>{col.header}</MetricLabel> : col?.header}</span>
                {sortable ? (
                  active ? (
                    sortDir === "asc" ? (
                      <ArrowUp size={14} strokeWidth={1.5} aria-hidden className="shrink-0 text-foreground" />
                    ) : (
                      <ArrowDown size={14} strokeWidth={1.5} aria-hidden className="shrink-0 text-foreground" />
                    )
                  ) : (
                    <ChevronsUpDown size={14} strokeWidth={1.5} aria-hidden className="shrink-0" />
                  )
                ) : null}
              </span>
            );
            return (
              <TableHead
                key={h.id}
                data-col-id={h.id}
                data-active-sort={active ? sortDir : undefined}
                data-dragging={isDragging ? "true" : undefined}
                data-drag-over={isDragOver ? "true" : undefined}
                draggable={mode !== "layout"}
                onDragStart={(e) => {
                  if (mode === "layout") return;
                  setDraggingColId(h.id);
                  e.dataTransfer?.setData("text/plain", h.id);
                  if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
                }}
                onDragOver={(e) => {
                  if (mode === "layout") return;
                  e.preventDefault();
                  if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
                  if (dragOverColId !== h.id) setDragOverColId(h.id);
                }}
                onDragLeave={() => {
                  if (dragOverColId === h.id) setDragOverColId(null);
                }}
                onDrop={(e) => {
                  if (mode === "layout") return;
                  e.preventDefault();
                  const sourceId = e.dataTransfer?.getData("text/plain") || draggingColId;
                  if (sourceId) reorderColumn(sourceId, h.id);
                  setDraggingColId(null);
                  setDragOverColId(null);
                }}
                onDragEnd={() => {
                  setDraggingColId(null);
                  setDragOverColId(null);
                }}
                resizable={mode !== "layout"}
                onResizeWidth={(w) => setColumnWidth(h.id, w)}
                style={widthStyle}
                className={cn(
                  "t-colhead text-muted-foreground select-none transition-colors",
                  mode !== "layout" && (active ? "bg-sorted-col text-foreground border-b-2 border-b-line" : "bg-muted"),
                  isDragging && "opacity-50",
                  isDragOver && "border-l-2 border-l-line bg-line-tint/40",
                  col?.align === "right" && "text-right",
                  col?.headClassName,
                )}
              >
                {sortable ? (
                  <button
                    type="button"
                    className={cn(
                      "inline-flex max-w-full items-end whitespace-normal",
                      col?.align === "right" && "ml-auto text-right",
                    )}
                    onClick={h.column.getToggleSortingHandler()}
                    tabIndex={mode === "layout" ? -1 : undefined}
                  >
                    {label}
                  </button>
                ) : (
                  label
                )}
              </TableHead>
            );
          })}
        </TableRow>
      ))}
    </TableHeader>
  );

  return (
    <div className="flex flex-col gap-4">
      {showBar ? (
        <div
          className="flex flex-wrap items-end gap-2.5 rounded-lg border border-border-soft bg-surface-inset p-2.5"
          data-slot="v2-filter-bar"
        >
          {filters?.search ? (
            <label className="flex max-w-sm flex-col gap-1">
              <span className="t-colhead text-muted-foreground">Search</span>
              <Input
                placeholder={searchPlaceholder}
                value={state.q}
                onChange={(e) => setState({ q: e.target.value })}
                className="bg-card"
              />
            </label>
          ) : null}
          {filters?.position ? (
            <SelectFilter label="Position" value={state.pos} options={positions} onChange={(pos) => setState({ pos })} />
          ) : null}
          {filters?.team ? (
            <SelectFilter label="Team" value={state.team} options={teams} onChange={(team) => setState({ team })} />
          ) : null}
          {filters?.game ? (
            <SelectFilter label="Game" value={state.game} options={games} onChange={(game) => setState({ game })} />
          ) : null}
          {filters?.salary ? (
            <span className="flex items-end gap-2">
              <label className="flex w-24 flex-col gap-1">
                <span className="t-colhead text-muted-foreground">Salary min</span>
                <Input
                  inputMode="numeric"
                  value={state.salMin}
                  onChange={(e) => setState({ salMin: e.target.value })}
                  className="bg-card"
                />
              </label>
              <label className="flex w-24 flex-col gap-1">
                <span className="t-colhead text-muted-foreground">Salary max</span>
                <Input
                  inputMode="numeric"
                  value={state.salMax}
                  onChange={(e) => setState({ salMax: e.target.value })}
                  className="bg-card"
                />
              </label>
            </span>
          ) : null}
          {filters?.pool ? (
            <SelectFilter label="Pool" value={state.pool} options={pools} onChange={(pool) => setState({ pool })} />
          ) : null}
          {filters?.health ? (
            <SelectFilter label="Status" value={state.health} options={healths} onChange={(health) => setState({ health })} />
          ) : null}
          {filters?.minProj ? (
            <label className="flex w-36 flex-col gap-1">
              <span className="t-colhead text-muted-foreground">{minProjLabel}</span>
              <Input
                inputMode="decimal"
                value={state.minProj}
                onChange={(e) => setState({ minProj: e.target.value })}
                className="bg-card"
              />
            </label>
          ) : null}
          {filters?.hideUnproj ? (
            <span className="flex items-end gap-2 pb-1">
              <label className="flex items-center gap-2 t-body text-foreground">
                <input
                  type="checkbox"
                  className="size-4"
                  checked={!state.showunproj}
                  onChange={(e) => setState({ showunproj: e.target.checked ? "" : "1" })}
                />
                Hide unprojected
              </label>
              <span className="t-caption text-muted-foreground">
                {state.showunproj
                  ? `${unprojCount} with no projection`
                  : `hiding ${unprojCount} with no projection`}
              </span>
            </span>
          ) : null}
        </div>
      ) : null}
      <section
        className={stickyHeader ? "card" : "card overflow-x-auto"}
        aria-label={ariaLabel}
      >
        {toolbar}
        {columnOrder.length > 0 ? (
          <div className="flex items-center justify-end border-b border-border-soft bg-surface-inset px-3 py-1.5">
            <button
              type="button"
              onClick={() => setColumnOrder([])}
              className="inline-flex items-center gap-1 rounded px-2 py-0.5 t-caption font-semibold text-muted-foreground hover:bg-card hover:text-foreground"
            >
              <RotateCcw size={13} aria-hidden />
              Reset column order
            </button>
          </div>
        ) : null}
        {stickyHeader ? (
          <div
            data-slot="sticky-head"
            className="sticky top-[var(--topbar-height)] z-[9] overflow-hidden border-b border-border bg-muted"
          >
            <table ref={headTableRef} className="caption-bottom text-sm">
              {headerRows("frozen")}
            </table>
          </div>
        ) : null}
        <Table containerRef={stickyHeader ? scrollRef : undefined} className={tableClassName}>
          {headerRows(stickyHeader ? "layout" : "normal")}
          <TableBody ref={bodyRef}>
            {visibleRows.length === 0 ? (
              <TableRow>
                <TableCell colSpan={orderedColumns.length} className="py-6 text-center t-caption">
                  {empty}
                </TableCell>
              </TableRow>
            ) : (
              <>
              {padTop > 0 ? (
                <TableRow aria-hidden>
                  <TableCell colSpan={orderedColumns.length} className="p-0" style={{ height: padTop, border: 0 }} />
                </TableRow>
              ) : null}
              {(virtual ? virtualItems.map((item) => ({ row: visibleRows[item.index]!, i: item.index, measure: true })) : visibleRows.map((row, i) => ({ row, i, measure: false }))).map(({ row, i, measure }) => {
                const extra = rowProps?.(row.original, i) ?? {};
                const stripe = i % 2 === 1;
                return (
                  <TableRow
                    key={row.id}
                    {...extra}
                    ref={measure ? rowVirtualizer.measureElement : undefined}
                    data-index={measure ? i : undefined}
                    className={cn(stripe && "bg-table-stripe", extra.className)}
                    onClick={onRowClick ? () => onRowClick(row.original) : extra.onClick}
                  >
                    {row.getVisibleCells().map((cell) => {
                      const col = orderedColumns.find((c) => c.id === cell.column.id);
                      const activeCol = sortId === cell.column.id;
                      const widthPx = colWidths[cell.column.id] ?? col?.size;
                      const cellStyle: React.CSSProperties | undefined =
                        widthPx != null
                          ? {
                              width: `${widthPx}px`,
                              minWidth: `${widthPx}px`,
                              maxWidth: `${widthPx}px`,
                            }
                          : col?.minSize != null
                            ? { minWidth: `${col.minSize}px` }
                            : undefined;
                      return (
                        <TableCell
                          key={cell.id}
                          data-col-id={cell.column.id}
                          data-active-sort={activeCol ? sortDir : undefined}
                          style={cellStyle}
                          className={cn(
                            col?.align === "right" && "text-right",
                            widthPx != null && "overflow-hidden text-ellipsis",
                            activeCol && "bg-sorted-col",
                            col?.className,
                          )}
                        >
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </TableCell>
                      );
                    })}
                  </TableRow>
                );
              })}
              {padBottom > 0 ? (
                <TableRow aria-hidden>
                  <TableCell colSpan={orderedColumns.length} className="p-0" style={{ height: padBottom, border: 0 }} />
                </TableRow>
              ) : null}
              </>
            )}
          </TableBody>
          {visibleRows.length > 0 && orderedColumns.some((c) => c.footer !== undefined) ? (
            <TableFooter data-slot="table-footer">
              <TableRow className="bg-surface-inset font-semibold hover:bg-surface-inset">
                {orderedColumns.map((col) => (
                  <TableCell
                    key={col.id}
                    className={cn(
                      "t-body font-semibold text-foreground",
                      col.align === "right" && "text-right tnum",
                      col.className,
                    )}
                  >
                    {col.footer ?? null}
                  </TableCell>
                ))}
              </TableRow>
            </TableFooter>
          ) : null}
        </Table>
      </section>
    </div>
  );
}

function SelectFilter({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: string;
  options: string[];
  onChange: (v: string) => void;
}) {
  return (
    <label className="flex flex-col gap-1">
      <span className="t-colhead text-muted-foreground">{label}</span>
      <select
        className="h-8 rounded-md border border-border bg-card px-2 t-body"
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">All</option>
        {options.map((o) => (
          <option key={o} value={o}>
            {o}
          </option>
        ))}
      </select>
    </label>
  );
}
