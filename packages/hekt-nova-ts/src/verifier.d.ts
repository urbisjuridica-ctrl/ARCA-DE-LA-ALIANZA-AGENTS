export interface VerifyOptions {
  trustedKeys?: Record<string, string> | null;
  expectedAudience?: string | null;
  seenNonces?: Set<string> | null;
  nowTs?: number | null;
  maxClockSkew?: number;
}

export interface VerificationOutcome {
  status: "VALID" | "WELL_FORMED" | "UNVERIFIED" | "REJECTED";
  reason: string;
  domains?: string[];
  action?: string;
}

export function isValidEd25519PublicKeyHex(pubHex: string): boolean;
export function verifyHeaderSignature(unsignedHeader: string, sigHex: string, pubHex: string): boolean;
export function canonicalizeTextBytes(text: string): Buffer;
export function verifySyntaxAndPolicy(raw: string): { status: string; reason: string };
export function verifyMessage(message: string, opts?: VerifyOptions): VerificationOutcome;

export interface HektMiddlewareOptions {
  trustedKeys?: Record<string, string>;
  expectedAudience?: string;
  seenNonces?: Set<string>;
  maxClockSkew?: number;
}
export function withHektNova<TReq, TRes>(
  handler: (req: TReq, verification: VerificationResult, ...rest: unknown[]) => Promise<TRes> | TRes,
  options?: HektMiddlewareOptions
): (req: TReq, ...rest: unknown[]) => Promise<TRes>;
