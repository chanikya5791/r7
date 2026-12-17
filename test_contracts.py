"""Independent black-box HTTP suite. No imports from product implementation."""
import json
import os
import time
import unittest
import uuid
from urllib.error import HTTPError
from urllib.request import Request, urlopen

USERS=os.environ.get("USERS_URL","http://127.0.0.1:3001")
CATALOG=os.environ.get("CATALOG_URL","http://127.0.0.1:3003")
ORDERS=os.environ.get("ORDERS_URL","http://127.0.0.1:3002")
SKU_1="000000000000000000000001"
SKU_2="000000000000000000000002"

def call(base, path, method="GET", body=None, token=None, headers=None):
    headers={"Accept":"application/json", **(headers or {})}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        headers["Content-Type"]="application/json"
    request=Request(base+path,method=method,headers=headers,data=json.dumps(body).encode() if body is not None else None)
    try:
        with urlopen(request,timeout=5) as reply:
            raw=reply.read()
            return reply.status,json.loads(raw) if raw else None
    except HTTPError as reply:
        raw=reply.read()
        return reply.code,json.loads(raw) if raw else None

class ShopLiteAssertions(unittest.TestCase):
    def request(self, code, base, path, **kwargs):
        observed, data=call(base,path,**kwargs)
        self.assertEqual(observed,code,(path,observed,data if observed >=400 else None))
        return data

    def login(self, email, password):
        response=self.request(200,USERS,"/auth/login",method="POST",body={"email":email,"password":password})
        self.assertEqual(response["tokenType"],"Bearer")
        self.assertIsInstance(response["expiresIn"],str)
        self.assertNotIn("password",response["user"])
        return response["token"], response["user"]

    def fixture_account(self):
        email=f"api-{uuid.uuid4().hex[:12]}@shoplite.local"
        password="Synthetic!123"
        created=self.request(201,USERS,"/auth/register",method="POST",body={"email":email,"password":password,"name":"API Test"})
        token,user=self.login(email,password)
        self.assertEqual(user,created)
        return token,user

    def test_user_lifecycle_and_roles(self):
        instead={"email":f"repeat-{uuid.uuid4().hex[:12]}@shoplite.local","password":"Synthetic!123","name":"Repeat"}
        self.request(201,USERS,"/auth/register",method="POST",body=instead)
        duplicate=self.request(409,USERS,"/auth/register",method="POST",body=instead)
        self.assertEqual(duplicate["error"]["code"],"EMAIL_EXISTS")
        token,user=self.login(instead["email"],instead["password"])
        self.assertEqual(self.request(200,USERS,"/users/me",token=token),user)
        self.assertEqual(self.request(200,USERS,"/users/"+user["id"],token=token),user)
        admin_token,admin=self.login("admin@shoplite.local","Admin123!")
        self.assertEqual(admin["role"],"admin")
        self.assertEqual(self.request(403,USERS,"/users",token=token)["error"]["code"],"FORBIDDEN")
        listing=self.request(200,USERS,"/users?page=1&limit=100",token=admin_token)
        self.assertGreaterEqual(listing["total"],3)
        self.assertTrue(any(row["email"]==instead["email"] for row in listing["items"]))
        self.request(401,USERS,"/auth/login",method="POST",body={"email":instead["email"],"password":"NotTheIssuedPassword"})

    def test_public_catalog_shape_and_filtering(self):
        result=self.request(200,CATALOG,"/products?q=SKU-1&inStock=true&sort=price_asc")
        self.assertGreaterEqual(result["total"],1)
        product=next((item for item in result["items"] if item["id"]==SKU_1),None)
        self.assertIsNotNone(product)
        self.assertEqual(set(product),{"id","sku","name","description","category","priceCents","stock","createdAt","updatedAt"})
        self.assertEqual(product["sku"],"SKU-1")
        self.assertEqual(product["priceCents"],1299)
        self.assertEqual(self.request(200,CATALOG,"/products/"+SKU_1),product)
        stock=self.request(200,CATALOG,"/products/"+SKU_1+"/stock")
        self.assertEqual(stock["stock"],product["stock"])
        self.assertTrue(stock["inStock"])
        self.assertTrue(any(row["category"]=="home" and row["count"]>=2
                            for row in self.request(200,CATALOG,"/categories")["items"]))

    def test_catalog_admin_changes_are_observable_and_reversible(self):
        token,_=self.login("admin@shoplite.local","Admin123!")
        sku=f"API-{uuid.uuid4().hex[:10].upper()}"
        created=self.request(201,CATALOG,"/products",method="POST",token=token,
                    body={"sku":sku,"name":"Temporary API product","category":"api-fixture","priceCents":900,"stock":5})
        path="/products/"+created["id"]
        try:
            updated=self.request(200,CATALOG,path,method="PATCH",token=token,body={"priceCents":1100,"stock":7})
            self.assertEqual((updated["sku"],updated["priceCents"],updated["stock"]),(sku,1100,7))
            self.assertEqual(self.request(200,CATALOG,path),updated)
            self.assertEqual(self.request(200,CATALOG,path+"/stock")["stock"],7)
        finally:
            self.request(204,CATALOG,path,method="DELETE",token=token)
        self.request(404,CATALOG,path)

    def test_worker_reservation_is_atomic_and_replay_safe(self):
        token,admin=self.login("admin@shoplite.local","Admin123!")
        headers={"X-ShopLite-Worker-Key":os.environ.get("WORKER_KEY","shoplite-local-fixture-worker")}
        ids=[]
        oid=str(uuid.uuid4())
        try:
            for i in range(2):
                product=self.request(201,CATALOG,"/products",method="POST",token=token,body={
                     "sku":f"RV-{uuid.uuid4().hex[:12].upper()}", "name":f"Reservation fixture {i}",
                     "category":"api-fixture","priceCents":123,"stock":3})
                ids.append(product["id"])
            def stock(product_id):
                return self.request(200,CATALOG,"/products/"+product_id+"/stock")["stock"]
            body={"orderId":oid,"userId":admin["id"],"items":[
                {"productId":ids[0],"quantity":1},{"productId":ids[1],"quantity":4}]}
            error=self.request(409,CATALOG,"/internal/reservations",method="POST",body=body,headers=headers)
            self.assertEqual(error["error"]["code"],"INSUFFICIENT_STOCK")
            self.assertEqual([stock(pid) for pid in ids],[3,3])
            body["items"][1]["quantity"]=2
            self.assertEqual(self.request(201,CATALOG,"/internal/reservations",method="POST",body=body,headers=headers)["state"],"RESERVED")
            self.request(200,CATALOG,"/internal/reservations",method="POST",body=body,headers=headers)
            self.assertEqual([stock(pid) for pid in ids],[2,1])
            for _ in range(2):
                self.request(200,CATALOG,"/internal/reservations/"+oid,method="DELETE",headers=headers)
            self.assertEqual([stock(pid) for pid in ids],[3,3])
            events=self.request(200,CATALOG,"/activity?orderId="+oid,token=token)["items"]
            self.assertEqual([entry["type"] for entry in events],["STOCK_RESERVED","STOCK_RELEASED"])
        finally:
            self.request(200,CATALOG,"/internal/reservations/"+oid,method="DELETE",headers=headers)
            for pid in ids:
                self.request(204,CATALOG,"/products/"+pid,method="DELETE",token=token)

class OrdersFlow(ShopLiteAssertions):
    def await_order(self,order_id,token,target,activity_kind):
        until=time.monotonic()+float(os.environ.get("R7_EVENT_TIMEOUT","25"))
        most_recent=None
        while time.monotonic() < until:
            order=self.request(200,ORDERS,"/orders/"+order_id,token=token)
            history=self.request(200,CATALOG,"/activity?orderId="+order_id,token=token)["items"]
            most_recent=(order["status"],[x["type"] for x in history])
            if order["status"]==target and activity_kind in most_recent[1]:
                return order,history
            time.sleep(.2)
        self.fail(f"Did not observe {target} and {activity_kind}; got {most_recent}")

    def test_checkout_multi_line_event_and_cancellation_restore_stock(self):
        token,customer=self.fixture_account()
        other_token,_=self.fixture_account()
        start={pid:self.request(200,CATALOG,"/products/"+pid+"/stock")["stock"] for pid in (SKU_1,SKU_2)}
        order=self.request(201,ORDERS,"/orders",method="POST",token=token,
             body={"items":[{"productId":SKU_1,"quantity":2},{"productId":SKU_2,"quantity":1}]})
        self.assertEqual(order["userId"],customer["id"])
        self.assertEqual(order["totalCents"],5097)
        self.assertEqual(order["currency"],"USD")
        self.assertCountEqual([(item["productId"],item["quantity"],item["lineTotalCents"]) for item in order["items"]],
                              [(SKU_1,2,2598),(SKU_2,1,2499)])
        order_id=order["id"]
        try:
            _,history=self.await_order(order_id,token,"PROCESSED","ORDER_PROCESSED")
            self.assertTrue(any(x["type"]=="STOCK_RESERVED" for x in history))
            self.assertEqual(self.request(200,CATALOG,"/products/"+SKU_1+"/stock")["stock"],start[SKU_1]-2)
            self.assertEqual(self.request(200,CATALOG,"/products/"+SKU_2+"/stock")["stock"],start[SKU_2]-1)
            self.assertEqual(self.request(200,CATALOG,"/activity?orderId="+order_id,token=other_token)["items"],[])
        finally:
            status,data=call(ORDERS,"/orders/"+order_id+"/cancel",method="POST",token=token)
            self.assertIn(status,(200,202),data)
            self.await_order(order_id,token,"CANCELLED","STOCK_RELEASED")
        for pid, quantity in start.items():
            self.assertEqual(self.request(200,CATALOG,"/products/"+pid+"/stock")["stock"],quantity)

def suite(full):
    result=unittest.TestSuite()
    for cls in (ShopLiteAssertions,OrdersFlow) if full else (ShopLiteAssertions,):
        methods=unittest.defaultTestLoader.getTestCaseNames(cls)
        result.addTests(cls(m) for m in methods if cls is ShopLiteAssertions or m in cls.__dict__)
    return result

if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument("--lane",choices=("full","services"),default="full")
    selected=parser.parse_args()
    outcome=unittest.TextTestRunner(verbosity=2).run(suite(selected.lane=="full"))
    raise SystemExit(0 if outcome.wasSuccessful() else 1)

