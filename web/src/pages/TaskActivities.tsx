import { activityLabels, type TaskActivity } from "../api/types";

export function TaskActivitiesField({
  activities,
  onChange,
  confirmed,
  onConfirm,
}: {
  activities: TaskActivity[];
  onChange: (activities: TaskActivity[]) => void;
  confirmed: boolean;
  onConfirm: (confirmed: boolean) => void;
}) {
  return (
    <fieldset>
      <legend>本次任务活动（可复选）</legend>
      <p>按本次需求选择目标；项目权限与工具能力不会自动扩大本次活动。</p>
      {(Object.keys(activityLabels) as TaskActivity[]).map((activity) => (
        <label className="check" key={activity}>
          <input
            type="checkbox"
            checked={activities.includes(activity)}
            onChange={(event) => {
              onChange(
                event.target.checked
                  ? [...activities, activity]
                  : activities.filter((item) => item !== activity),
              );
              onConfirm(false);
            }}
          />
          {activityLabels[activity]}
        </label>
      ))}
      <label className="check">
        <input
          type="checkbox"
          required
          checked={confirmed}
          onChange={(event) => onConfirm(event.target.checked)}
        />
        我已确认上述活动符合本次完整需求，并冻结到新输入
      </label>
      {!activities.length && <p role="status">请至少选择一项本次活动。</p>}
    </fieldset>
  );
}
