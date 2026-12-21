import type { LoginResponse } from '../api/types';

export type PartitionDraft = { expected: string | null; selected: string[]; reason: string; acknowledged: boolean };

export interface IntakeReviewContext {
  sessionKey: string;
  refId: string;
  batch?: { id: string; position: number; filename: string };
  selected?: string;
  draft?: PartitionDraft | null;
}

export function intakeSessionKey(session: LoginResponse | null): string {
  return `${session?.organization_id}:${session?.user_id}:${session?.role}`;
}

// History stores the local reading context. All permissions and the saved partition
// are resolved again before the draft can be displayed or submitted.
export function intakeReviewContext(state: unknown, session: LoginResponse | null): IntakeReviewContext | undefined {
  const context = (state as { intakeReview?: IntakeReviewContext } | null)?.intakeReview;
  return session && context?.sessionKey === intakeSessionKey(session) ? context : undefined;
}
