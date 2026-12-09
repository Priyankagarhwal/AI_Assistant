import { useEffect, useState } from "react";
import DashboardCard from "../components/DashboardCard";
import api from "../api/axios";

export default function Dashboard() {
  const [stats, setStats] = useState({ total_workspaces: 0, total_documents: 0, total_chats: 0 });
  const [workspaces, setWorkspaces] = useState([]);

  useEffect(() => {
    api.get("/dashboard/").then((r) => setStats(r.data));
    api.get("/workspace/").then((r) => setWorkspaces(r.data));
  }, []);

  return (
    <div>
      <h1 className="text-4xl font-bold">Dashboard</h1>
      <p className="text-gray-500 mt-2">Welcome to KnowledgeHub AI</p>

      <div className="grid grid-cols-1 md:grid-cols-4 gap-6 mt-8">
        <DashboardCard title="Workspaces" value={stats.total_workspaces} />
        <DashboardCard title="Documents" value={stats.total_documents} />
        <DashboardCard title="Conversations" value={stats.total_conversations ?? 0} />
        <DashboardCard title="Questions answered" value={stats.total_chats} />
      </div>

      <h2 className="text-xl font-bold mt-10">Answer quality</h2>
      <div className="grid grid-cols-2 md:grid-cols-5 gap-6 mt-4">
        <DashboardCard title="Helpful 👍" value={stats.thumbs_up ?? 0} />
        <DashboardCard title="Not helpful 👎" value={stats.thumbs_down ?? 0} />
        <DashboardCard title="Uncited answers" value={stats.ungrounded_answers ?? 0} />
        <DashboardCard title="Verified-answer hits" value={stats.cache_hits ?? 0} />
        <DashboardCard
          title="Avg response"
          value={stats.avg_latency_ms ? `${(stats.avg_latency_ms / 1000).toFixed(1)}s` : "-"}
        />
      </div>

      <div className="bg-white rounded-xl shadow p-6 mt-8">
        <h2 className="text-2xl font-bold">Recent Workspaces</h2>
        {workspaces.length === 0 ? (
          <p className="text-gray-500 mt-3">No workspaces available.</p>
        ) : (
          <ul className="mt-4 space-y-2">
            {workspaces.slice(0, 5).map((ws) => (
              <li key={ws.workspace_id} className="flex justify-between border-b pb-2">
                <span className="font-medium">{ws.name}</span>
                <span className="text-gray-400 text-sm">{ws.description}</span>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
