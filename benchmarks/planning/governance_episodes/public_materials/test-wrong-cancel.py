def test_completed_cancel_expectation(client):
    response = client.post("/exports/completed/cancel")
    assert response.status_code == 200
