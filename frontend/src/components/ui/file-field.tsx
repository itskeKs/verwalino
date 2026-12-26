import { forwardRef, useId, useState, type InputHTMLAttributes } from "react";
import "./file-field.css";
import { BreakableText } from "./BreakableText";

type FileProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "defaultValue"> & {
  caption?: string;
  /** What the status says while the input holds no file: a consumer that stages the files and clears the input names them here. */
  heldStatus?: string;
};

export const FileField = forwardRef<HTMLInputElement, FileProps>(function FileField(
  { caption, heldStatus, id, multiple, onChange, "aria-describedby": describedBy, ...props }, ref,
) {
  const status = useId();
  const [selection, setSelection] = useState("");
  const fieldId = id ?? status + "-input";
  const control = <span className="ui-file">
    <span className="ui-file-button">
      <input {...props} id={fieldId} ref={ref} type="file" multiple={multiple} className="ui-file-input"
        aria-describedby={[describedBy, status].filter(Boolean).join(" ")}
        onInput={event => { if (!event.currentTarget.files?.length) setSelection(""); }}
        onChange={event => {
          onChange?.(event);
          const files = event.currentTarget.files;
          setSelection(files && files.length > 1 ? `${files.length} Dateien ausgewählt` : files?.[0]?.name ?? "");
        }} />
      <span className="btn" aria-hidden="true">{multiple ? "Dateien auswählen" : "Datei auswählen"}</span>
    </span>
    <span id={status} aria-live="polite"><BreakableText>{selection || heldStatus || "Keine Datei ausgewählt"}</BreakableText></span>
  </span>;
  return caption ? <span className="ui-file-field"><label htmlFor={fieldId}>{caption}</label>{control}</span> : control;
});
