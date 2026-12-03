import { Skeleton } from "@/components/ui/skeleton";

/** Route-level loading placeholder: title, toolbar, then a card grid or table rows. */
export function PageSkeleton({
  label,
  variant = "table",
  rows = 10,
}: {
  label: string;
  variant?: "table" | "cards" | "detail";
  rows?: number;
}) {
  return (
    <div className="flex flex-col gap-4" aria-busy="true" aria-live="polite">
      <span className="sr-only">{`Loading ${label}`}</span>
      <div className="flex items-center justify-between gap-4">
        <Skeleton className="h-7 w-48" />
        <Skeleton className="h-8 w-40" />
      </div>
      <div className="flex gap-2 overflow-hidden">
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} className="h-10 w-28 shrink-0" />
        ))}
      </div>
      {variant === "cards" ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {Array.from({ length: rows }, (_, i) => (
            <Skeleton key={i} className="h-40" />
          ))}
        </div>
      ) : variant === "detail" ? (
        <div className="flex flex-col gap-4">
          <Skeleton className="h-28" />
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Skeleton className="h-64" />
            <Skeleton className="h-64" />
          </div>
          <Skeleton className="h-80" />
        </div>
      ) : (
        <div className="card flex flex-col gap-2 p-4">
          {Array.from({ length: rows }, (_, i) => (
            <Skeleton key={i} className="h-9" />
          ))}
        </div>
      )}
    </div>
  );
}
