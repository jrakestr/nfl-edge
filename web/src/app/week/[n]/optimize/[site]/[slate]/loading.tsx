import { PageSkeleton } from "@/components/PageSkeleton";

export default function Loading() {
  return <PageSkeleton label="optimizer" variant="table" rows={14} />;
}
