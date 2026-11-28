import { timingSafeEqual } from "node:crypto";

export function isAuthorizedDeliveryRevalidation(supplied: string | null, configured: string | undefined) {
  if (!configured || configured.length < 32 || !supplied) {
    return false;
  }
  const expectedBytes = Buffer.from(configured, "utf8");
  const suppliedBytes = Buffer.from(supplied, "utf8");
  return expectedBytes.length === suppliedBytes.length && timingSafeEqual(expectedBytes, suppliedBytes);
}
