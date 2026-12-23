import { act, fireEvent, screen, within } from "@testing-library/react";

export async function confirmInApp(action: string) {
  const dialog = within(screen.getByRole("dialog"));
  await act(async () => { fireEvent.click(dialog.getByRole("button", { name: action })); });
}
