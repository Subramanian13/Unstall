import * as Dialog from '@radix-ui/react-dialog'
import { X } from 'lucide-react'
import type { ReactNode } from 'react'
export function Modal({ children, title, description, open, onOpenChange }: {
  children: ReactNode; title: string; description: string; open: boolean; onOpenChange: (open: boolean) => void
}) {
  return <Dialog.Root open={open} onOpenChange={onOpenChange}><Dialog.Portal>
    <Dialog.Overlay className="dialog-overlay"/>
    <Dialog.Content className="dialog-content">
      <Dialog.Close className="dialog-close" aria-label="Close dialog"><X size={18}/></Dialog.Close>
      <Dialog.Title className="dialog-title">{title}</Dialog.Title>
      <Dialog.Description className="muted">{description}</Dialog.Description>
      <div className="dialog-body">{children}</div>
    </Dialog.Content>
  </Dialog.Portal></Dialog.Root>
}
