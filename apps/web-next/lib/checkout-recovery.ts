import { getStoredUser, getToken } from "@/lib/auth-client";

const LAST_OWNER_KEY = "mw_checkout_recovery_last_owner";
const ACCOUNT_KEY_PREFIX = "mw_checkout_recovery_account_";

type RecoveryIdentifiers = { checkoutToken: string | null; paymentIntentId: string | null };

function readForOwner(ownerId: string | null): RecoveryIdentifiers {
  if (!ownerId) return { checkoutToken: null, paymentIntentId: null };
  try {
    const stored = JSON.parse(window.sessionStorage.getItem(`${ACCOUNT_KEY_PREFIX}${ownerId}`) || "null");
    return {
      checkoutToken: typeof stored?.checkoutToken === "string" ? stored.checkoutToken : null,
      paymentIntentId: typeof stored?.paymentIntentId === "string" ? stored.paymentIntentId : null
    };
  } catch {
    return { checkoutToken: null, paymentIntentId: null };
  }
}

export function saveCheckoutRecoveryIdentifiers(checkoutToken: string | null, paymentIntentId: string | null = null) {
  if (typeof window === "undefined") return;
  const ownerId = getToken() ? getStoredUser()?.id : null;
  if (!ownerId) return;
  const previous = readForOwner(String(ownerId));
  const sameCheckout = !checkoutToken || checkoutToken === previous.checkoutToken;
  window.sessionStorage.setItem(`${ACCOUNT_KEY_PREFIX}${ownerId}`, JSON.stringify({
    checkoutToken: checkoutToken || previous.checkoutToken,
    paymentIntentId: paymentIntentId || (sameCheckout ? previous.paymentIntentId : null)
  }));
  window.sessionStorage.setItem(LAST_OWNER_KEY, String(ownerId));
}

export function loadCheckoutRecoveryIdentifiers(activeToken: string | null = getToken()) {
  if (typeof window === "undefined") return { checkoutToken: null, paymentIntentId: null };
  const currentUserId = activeToken ? getStoredUser()?.id : null;
  const ownerId = currentUserId ? String(currentUserId) : window.sessionStorage.getItem(LAST_OWNER_KEY);
  return readForOwner(ownerId);
}
