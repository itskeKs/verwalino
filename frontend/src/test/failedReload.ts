import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { expect, type Mock } from "vitest";

/** Fail the initial load immediately. Hold each subsequent response until the old alert clears. */
export function failedReload(error: Error) {
  let first = true;
  let rejectReload: (() => void) | undefined;

  function request(): Promise<never> {
    if (first) {
      first = false;
      return Promise.reject(error);
    }
    return new Promise((_, reject) => { rejectReload = () => reject(error); });
  }

  async function checkScroll(label: string, scroll: Mock) {
    expect(scroll).not.toHaveBeenCalled();
    for (const times of [1, 2]) {
      fireEvent.click(screen.getByRole("button", { name: label }));
      // Neither the press nor clearing the old message should move the page.
      expect(scroll).toHaveBeenCalledTimes(times - 1);
      await waitFor(() => expect(screen.queryByRole("alert")).not.toBeInTheDocument());
      expect(scroll).toHaveBeenCalledTimes(times - 1);
      if (!rejectReload) throw new Error("The reload did not request the list");
      const respond = rejectReload;
      await act(async () => respond());
      rejectReload = undefined;
      await waitFor(() => expect(scroll).toHaveBeenCalledTimes(times));
    }
  }

  return { request, checkScroll };
}
