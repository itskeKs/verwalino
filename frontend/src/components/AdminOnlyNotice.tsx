import { Notice } from "./ui/notice";

/** The refusal of every page that only the owner and administrators may use: one notice, one wording.
 *  A page that has no heading of its own around the refusal passes its `title`, so that it still has one. */
export function AdminOnlyNotice({ title }: { title?: string }) {
  const notice = <Notice tone="warning">Zugriff nur für Inhaber/Admin.</Notice>;
  return title ? <div className="grid gap-6 [&>*]:!my-0"><h1>{title}</h1>{notice}</div> : notice;
}
