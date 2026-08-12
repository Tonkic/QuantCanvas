import type { StrategyDescriptor } from "./types";

export default function StrategyConfigFields({
  strategies,
  strategyId,
  config,
  onSelect,
  onChange,
}: {
  strategies: StrategyDescriptor[];
  strategyId: string;
  config: Record<string, number | boolean | string>;
  onSelect: (strategyId: string) => void;
  onChange: (config: Record<string, number | boolean | string>) => void;
}) {
  const descriptor = strategies.find((item) => item.id === strategyId);
  const update = (name: string, value: number | boolean | string) =>
    onChange({ ...config, [name]: value });
  return (
    <>
      <label>策略
        <select value={strategyId} onChange={(event) => onSelect(event.target.value)}>
          {strategies.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
      </label>
      <p className="description">{descriptor?.description ?? "正在读取策略目录…"}</p>
      {descriptor && <div className="capability-list">
        {descriptor.capabilities.map((item) => <span key={item}>{item}</span>)}
      </div>}
      {descriptor?.parameters.map((parameter) => <label key={parameter.name}>
        {parameter.label}
        {parameter.kind === "boolean" ? (
          <input type="checkbox" checked={Boolean(config[parameter.name])} onChange={(event) => update(parameter.name, event.target.checked)} />
        ) : parameter.kind === "choice" ? (
          <select value={String(config[parameter.name] ?? parameter.default)} onChange={(event) => update(parameter.name, event.target.value)}>
            {(parameter.choices ?? []).map((choice) => <option value={choice} key={choice}>{choice === "off" ? "关闭" : choice}</option>)}
          </select>
        ) : (
          <input type="number" min={parameter.minimum} max={parameter.maximum} step={parameter.step} value={Number(config[parameter.name] ?? parameter.default)} onChange={(event) => {
            const value = Number(event.target.value);
            if (Number.isFinite(value)) update(parameter.name, value);
          }} />
        )}
        {parameter.description && <small>{parameter.description}</small>}
      </label>)}
      {descriptor && <small className="strategy-source">v{descriptor.version} · {descriptor.source}</small>}
    </>
  );
}
