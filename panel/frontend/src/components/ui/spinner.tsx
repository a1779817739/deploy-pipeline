import * as React from "react";
import { LoaderCircle } from "lucide-react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "./utils";

export const spinnerVariants = cva(
  "inline-flex shrink-0 items-center justify-center text-current [&_svg]:animate-spin",
  {
    variants: {
      size: {
        sm: "size-4 [&_svg]:size-4",
        default: "size-5 [&_svg]:size-5",
        lg: "size-6 [&_svg]:size-6",
        xl: "size-8 [&_svg]:size-8",
      },
    },
    defaultVariants: {
      size: "default",
    },
  },
);

export interface SpinnerProps
  extends Omit<React.HTMLAttributes<HTMLSpanElement>, "children">,
    VariantProps<typeof spinnerVariants> {
  label?: string;
}

export const Spinner = React.forwardRef<HTMLSpanElement, SpinnerProps>(
  ({ className, size, label = "Loading", ...props }, ref) => (
    <span
      ref={ref}
      data-slot="spinner"
      role="status"
      aria-label={label}
      aria-live="polite"
      className={cn(spinnerVariants({ size }), className)}
      {...props}
    >
      <LoaderCircle aria-hidden="true" />
    </span>
  ),
);

Spinner.displayName = "Spinner";
