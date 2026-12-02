import type { DeliveryEstimate } from "@/lib/delivery-estimate";

export function sameDeliveryEstimate(
  displayed: DeliveryEstimate | null,
  authoritative: DeliveryEstimate | null
) {
  return Boolean(
    displayed && authoritative && displayed.automatic_delivery_at &&
    displayed.start_date === authoritative.start_date &&
    displayed.end_date === authoritative.end_date &&
    displayed.automatic_delivery_at === authoritative.automatic_delivery_at
  );
}
