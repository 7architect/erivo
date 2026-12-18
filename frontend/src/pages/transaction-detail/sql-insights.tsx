import { useTranslation } from "react-i18next";
import { HighlightedCode } from "@/components/highlighted-code";
import type { TransactionDetail } from "@/entities/transaction";
import { useFormatters } from "@/shared/hooks/use-formatters";
import { Accordion, AccordionContent, AccordionItem, AccordionTrigger } from "@/shared/ui/accordion";
import { Badge } from "@/shared/ui/badge";
import { Button } from "@/shared/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/shared/ui/card";

export function SqlInsights({ insights, selected, onInspect }: {
	insights: NonNullable<TransactionDetail["insights"]>;
	selected: string | null;
	onInspect: (span: string) => void;
}) {
	const { t } = useTranslation();
	const format = useFormatters();
	return (
		<Card size="sm">
			<CardHeader>
				<CardTitle>{t("transactions.insights.title")} · {format.number(insights.length)}</CardTitle>
				<CardDescription>{t("transactions.insights.heuristic")}</CardDescription>
			</CardHeader>
			<CardContent className="max-h-96 overflow-auto">
				<Accordion type="single" collapsible>
					{insights.map(({ type, query, durationMs, spanIds }) => {
						const id = `${type}:${spanIds[0]}`;
						const repeated = type === "n_plus_one";
						const duration = format.duration(durationMs);
						return (
							<AccordionItem key={id} value={id}>
								<AccordionTrigger className="min-w-0 gap-2">
									<span className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
										<Badge variant="secondary">{repeated
											? t("transactions.insights.repeated", { times: format.number(spanIds.length) })
											: t("transactions.insights.slow")}</Badge>
										<code className="order-last basis-full truncate text-xs sm:order-none sm:flex-1">{query}</code>
										<span className="ml-auto tabular-nums">{repeated ? t("transactions.insights.total", { duration }) : duration}</span>
									</span>
								</AccordionTrigger>
								<AccordionContent>
									<HighlightedCode code={query} language="sql" file={t("transactions.insights.normalized")} />
									<p className="my-2 text-muted-foreground">{t("transactions.insights.inspect")}</p>
									<div className="flex flex-wrap gap-1">
										{spanIds.map((span) => (
											<Button key={span} size="sm" variant={selected === span ? "default" : "outline"}
												className="max-w-full font-mono text-xs" onClick={() => onInspect(span)}>
												<span className="truncate">{span}</span>
											</Button>
										))}
									</div>
								</AccordionContent>
							</AccordionItem>
						);
					})}
				</Accordion>
			</CardContent>
		</Card>
	);
}
