import { revalidateTag } from "next/cache";
import { DELIVERY_ESTIMATE_CACHE_TAG } from "@/lib/delivery-estimate";
import { isAuthorizedDeliveryRevalidation } from "@/lib/delivery-revalidation-auth";

export const runtime = "nodejs";

export async function POST(request: Request) {
  const configured = process.env.DELIVERY_ESTIMATE_REVALIDATION_SECRET;
  const supplied = request.headers.get("x-delivery-revalidation-secret");
  if (!isAuthorizedDeliveryRevalidation(supplied, configured)) {
    return Response.json({ revalidated: false }, { status: 401, headers: { "Cache-Control": "no-store" } });
  }

  revalidateTag(DELIVERY_ESTIMATE_CACHE_TAG);
  return Response.json({ revalidated: true }, { headers: { "Cache-Control": "no-store" } });
}
