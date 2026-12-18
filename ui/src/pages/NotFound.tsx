import { Link } from "react-router";
import { Card } from "../components/ui";

export function NotFound() {
  return (
    <Card title="No such page">
      <p>
        <Link to="/">Back to the workflows</Link>
      </p>
    </Card>
  );
}
