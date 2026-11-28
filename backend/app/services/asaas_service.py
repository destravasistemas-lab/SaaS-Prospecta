import hmac

import httpx
from typing import Optional
from datetime import datetime, timedelta, timezone
import logging

from app.core.config import settings

logger = logging.getLogger(__name__)


class AsaasService:
    """Service to integrate with Asaas payment gateway"""
    
    def __init__(self):
        self.api_key = settings.asaas_api_key
        self.base_url = (
            "https://api-sandbox.asaas.com/v3" 
            if settings.asaas_mode == "sandbox" 
            else "https://api.asaas.com/v3"
        )
        self.headers = {
            "access_token": self.api_key,
            "Content-Type": "application/json"
        }
    
    async def create_customer(self, 
                             name: str, 
                             email: str, 
                             cpf_cnpj: Optional[str] = None) -> dict:
        """Create a customer in Asaas"""
        try:
            payload = {
                "name": name,
                "email": email,
            }
            if cpf_cnpj:
                payload["cpfCnpj"] = cpf_cnpj
            
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.base_url}/customers",
                    json=payload,
                    headers=self.headers,
                    timeout=10.0
                )
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(f"Error creating customer in Asaas: {e}")
            raise
    
    async def create_payment(self,
                            customer_id: str,
                            value: float,
                            due_date: str,
                            description: str,
                            billing_type: str = "PIX",
                            redirect_url: str | None = None) -> dict:
        """
        Create a payment/charge in Asaas
        
        Args:
            customer_id: Asaas customer ID
            value: Payment value (R$)
            due_date: Due date (YYYY-MM-DD)
            description: Payment description
            billing_type: PIX, BOLETO, CREDIT_CARD, etc
        """
        try:
            payload = {
                "customer": customer_id,
                "value": value,
                "dueDate": due_date,
                "description": description,
                "billingType": billing_type,
                "reminders": {
                    "status": "ENABLED"
                },
            }
            if redirect_url:
                payload["redirectUrl"] = redirect_url
            
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.base_url}/payments",
                    json=payload,
                    headers=self.headers,
                    timeout=10.0
                )
                response.raise_for_status()
                return response.json()
        except httpx.HTTPStatusError as e:
            logger.error(f"Asaas payment error {e.response.status_code}: {e.response.text}")
            raise
        except Exception as e:
            logger.error(f"Error creating payment in Asaas: {e}")
            raise
    
    async def get_payment(self, payment_id: str) -> dict:
        """Get payment details"""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/payments/{payment_id}",
                    headers=self.headers,
                    timeout=10.0
                )
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(f"Error getting payment from Asaas: {e}")
            raise
    
    async def list_payments(self, customer_id: Optional[str] = None) -> dict:
        """List payments"""
        try:
            params = {}
            if customer_id:
                params["customer"] = customer_id
            
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.base_url}/payments",
                    headers=self.headers,
                    params=params,
                    timeout=10.0
                )
                response.raise_for_status()
                return response.json()
        except Exception as e:
            logger.error(f"Error listing payments from Asaas: {e}")
            raise
    
    async def _call(self, method: str, path: str, **kwargs) -> dict:
        async with httpx.AsyncClient() as client:
            response = await client.request(method, f"{self.base_url}{path}", headers=self.headers, timeout=15.0, **kwargs)
        if response.status_code >= 400:
            logger.error("Asaas %s %s -> %s: %s", method, path, response.status_code, response.text[:300])
        response.raise_for_status()
        return response.json()

    async def create_subscription(self, customer_id: str, value: float, next_due_date: str,
                                  description: str, external_reference: str | None = None,
                                  billing_type: str = "UNDEFINED") -> dict:
        """Assinatura mensal.

        UNDEFINED: a fatura aceita Pix, boleto ou cartão, e o Asaas oferece o Pix Automático
        quando a conta tem. CREDIT_CARD sem dados do cartão: o cliente digita o cartão na página
        de pagamento do Asaas (invoiceUrl) e as próximas mensalidades são cobradas nele.
        """
        payload = {
            "customer": customer_id, "billingType": billing_type, "value": value,
            "nextDueDate": next_due_date, "cycle": "MONTHLY", "description": description,
        }
        if external_reference:
            payload["externalReference"] = external_reference
        try:
            return await self._call("POST", "/subscriptions", json=payload)
        except httpx.HTTPStatusError as exc:
            # Conta sem Pix Automático liberado: assina sem a oferta em vez de falhar
            text = exc.response.text.lower()
            if billing_type == "CREDIT_CARD" or exc.response.status_code != 400 or not ("pix autom" in text or "pixautomatic" in text):
                raise
            logger.warning("Asaas recusou o Pix Automático na assinatura; criando sem ele")
            return await self._call("POST", "/subscriptions", json={**payload, "pixAutomaticAuthorizationMode": "DISABLED"})

    async def get_subscription(self, subscription_id: str) -> dict:
        return await self._call("GET", f"/subscriptions/{subscription_id}")

    async def cancel_subscription(self, subscription_id: str) -> dict:
        return await self._call("DELETE", f"/subscriptions/{subscription_id}")

    async def subscription_payments(self, subscription_id: str) -> list[dict]:
        return (await self._call("GET", f"/subscriptions/{subscription_id}/payments")).get("data", [])

    async def subscription_pix_authorization(self, subscription_id: str) -> dict | None:
        """Autorização de Pix Automático que o Asaas cria com a assinatura (a ativa, se houver)."""
        data = (await self._call("GET", "/pix/automatic/authorizations",
                                 params={"subscriptionId": subscription_id, "limit": 10})).get("data") or []
        return next((a for a in data if a.get("status") == "ACTIVE"), data[0] if data else None)

    async def cancel_pix_authorization(self, authorization_id: str) -> dict:
        return await self._call("DELETE", f"/pix/automatic/authorizations/{authorization_id}")

    async def get_pix_qr(self, payment_id: str) -> dict:
        """QR Code do Pix da cobrança: {encodedImage, payload, expirationDate}."""
        return await self._call("GET", f"/payments/{payment_id}/pixQrCode")

    def calculate_due_date(self, days_ahead: int = 7) -> str:
        """Calculate due date (days from now)"""
        due_date = datetime.now(timezone.utc) + timedelta(days=days_ahead)
        return due_date.strftime("%Y-%m-%d")
    
    def verify_webhook_signature(self, token: str) -> bool:
        """Token do webhook igual ao ASAAS_WEBHOOK_TOKEN. Sem token configurado, nada é aceito."""
        expected = settings.asaas_webhook_token or ""
        return bool(expected) and hmac.compare_digest((token or "").encode(), expected.encode())

    async def list_payments(self, offset: int = 0, limit: int = 100) -> dict:
        """Cobranças da conta no Asaas, mais recentes primeiro ({data, hasMore, totalCount})."""
        return await self._call("GET", "/payments", params={"offset": offset, "limit": limit})


# Global instance
asaas_service = AsaasService()
