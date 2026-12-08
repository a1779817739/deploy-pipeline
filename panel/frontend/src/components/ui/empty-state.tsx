import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "./utils";

export const emptyStateVariants = cva(
  "flex flex-col items-center justify-center rounded-xl border border-dashed border-border bg-card/50 text-center",
  {
    variants: {
      size: {
        sm: "gap-3 px-4 py-6",
        default: "gap-4 px-6 py-10",
        lg: "gap-5 px-8 py-14",
      },
    },
    defaultVariants: {
      size: "default",
    },
  },
);

export interface EmptyStateProps
  extends Omit<React.HTMLAttributes<HTMLDivElement>, "title">,
    VariantProps<typeof emptyStateVariants> {
  icon?: React.ReactNode;
  title: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
}

export const EmptyState = React.forwardRef<HTMLDivElement, EmptyStateProps>(
  (
    {
      className,
      size,
      icon,
      title,
      description,
      action,
      role = "region",
      "aria-labelledby": ariaLabelledBy,
      "aria-describedby": ariaDescribedBy,
      ...props
    },
    ref,
  ) => {
    const titleId = React.useId();
    const descriptionId = React.useId();

    return (
      <div
        ref={ref}
        data-slot="empty-state"
        role={role}
        aria-labelledby={ariaLabelledBy ?? titleId}
        aria-describedby={
          ariaDescribedBy ?? (description ? descriptionId : undefined)
        }
        className={cn(emptyStateVariants({ size }), className)}
        {...props}
      >
        {icon ? (
          <div
            data-slot="empty-state-icon"
            aria-hidden="true"
            className={cn(
              "flex size-12 shrink-0 items-center justify-center rounded-xl bg-muted text-muted-foreground [&_svg]:size-6",
              size === "sm" && "size-10 rounded-lg [&_svg]:size-5",
              size === "lg" && "size-14 [&_svg]:size-7",
            )}
          >
            {icon}
          </div>
        ) : null}
        <div className="flex max-w-md flex-col gap-1.5">
          <h3
            id={titleId}
            data-slot="empty-state-title"
            className="text-base font-semibold leading-tight text-foreground"
          >
            {title}
          </h3>
          {description ? (
            <p
              id={descriptionId}
              data-slot="empty-state-description"
              className="text-sm text-muted-foreground"
            >
              {description}
            </p>
          ) : null}
        </div>
        {action ? (
          <div data-slot="empty-state-action" className="mt-1">
            {action}
          </div>
        ) : null}
      </div>
    );
  },
);

EmptyState.displayName = "EmptyState";
