import { cva, type VariantProps } from 'class-variance-authority'
import type { ComponentProps } from 'react'
import { cn } from '../../format'
const variants = cva('button', { variants: { variant: {
  default: 'button-primary', outline: 'button-outline', ghost: 'button-ghost', destructive: 'button-danger',
} }, defaultVariants: { variant: 'default' } })
export function Button({ className, variant, type = 'button', ...props }: ComponentProps<'button'> & VariantProps<typeof variants>) {
  return <button type={type} className={cn(variants({ variant }), className)} {...props}/>
}
