import { PageSkeleton } from "@/components/PageSkeleton";

export default function Loading() {
  return <PageSkeleton label="games" variant="cards" rows={6} />;
}
