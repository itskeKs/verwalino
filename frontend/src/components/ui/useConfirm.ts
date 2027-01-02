import { createContext, useContext } from "react";

export interface Confirmation {
  title: string;
  description: string;
  action: string;
  destructive?: boolean;
}

export const Confirm = createContext<(options: Confirmation) => Promise<boolean>>(async () => false);

export function useConfirm() {
  return useContext(Confirm);
}
